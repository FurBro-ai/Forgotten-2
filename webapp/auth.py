"""Accounts, password hashing, sessions, invites and simple rate limits."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .store import JsonStore

ROLES = ('admin', 'operator', 'viewer')
ROLE_RANK = {'viewer': 1, 'operator': 2, 'admin': 3}
LOGIN_RE = re.compile(r'^[A-Za-z0-9_.-]{3,32}$')
PBKDF2_ITERATIONS = 390_000


class AuthError(ValueError):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)
    return 'pbkdf2_sha256${}${}${}'.format(
        PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode('ascii'),
        base64.b64encode(digest).decode('ascii'),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, digest = encoded.split('$', 3)
        if algorithm != 'pbkdf2_sha256':
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.pbkdf2_hmac(
            'sha256', password.encode('utf-8'), base64.b64decode(salt), int(iterations)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def valid_login(value: str) -> bool:
    return bool(LOGIN_RE.fullmatch(value or ''))


def valid_password(value: str) -> bool:
    return isinstance(value, str) and 10 <= len(value) <= 200


def clean_text(value: Any, *, minimum: int = 0, maximum: int = 500) -> str:
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(value or '')).strip()
    if len(text) < minimum:
        raise AuthError('Слишком короткое значение.')
    if len(text) > maximum:
        text = text[:maximum]
    return text


def generate_password(length: int = 16) -> str:
    alphabet = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def public_user(user: dict) -> dict:
    return {
        'id': user['id'],
        'login': user['login'],
        'name': user.get('name') or user['login'],
        'role': user.get('role', 'viewer'),
        'active': bool(user.get('active', True)),
        'access': user.get('access', 'active'),
        'access_until': user.get('access_until'),
        'created_at': user.get('created_at'),
        'last_login': user.get('last_login'),
    }


class UserStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.store = JsonStore(self.path, {'version': 1, 'users': {}})

    async def load(self) -> None:
        await self.store.load()

    def _users(self, data: dict) -> dict:
        data.setdefault('version', 1)
        data.setdefault('users', {})
        return data['users']

    async def list(self) -> list[dict]:
        data = await self.store.read()
        return sorted(self._users(data).values(), key=lambda item: (item.get('created_at') or 0, item.get('login', '')))

    async def get(self, user_id: str) -> dict | None:
        data = await self.store.read()
        return self._users(data).get(str(user_id))

    async def by_login(self, login: str) -> dict | None:
        data = await self.store.read()
        wanted = (login or '').strip().lower()
        for user in self._users(data).values():
            if user.get('login', '').lower() == wanted:
                return user
        return None

    async def count_admins(self) -> int:
        data = await self.store.read()
        return sum(1 for user in self._users(data).values() if user.get('role') == 'admin' and user.get('active', True))

    async def create(
        self,
        *,
        login: str,
        password: str,
        name: str = '',
        role: str = 'viewer',
        access: str = 'active',
        access_until: float | None = None,
        created_by: str | None = None,
    ) -> dict:
        login = (login or '').strip().lower()
        if not valid_login(login):
            raise AuthError('Логин: 3–32 символа, только латиница, цифры, точка, дефис и подчёркивание.')
        if not valid_password(password):
            raise AuthError('Пароль должен содержать от 10 до 200 символов.')
        if role not in ROLES:
            raise AuthError('Неизвестная роль.')
        if await self.by_login(login):
            raise AuthError('Такой логин уже занят.')

        user = {
            'id': uuid.uuid4().hex,
            'login': login,
            'name': clean_text(name, maximum=80) or login,
            'role': role,
            'active': True,
            'access': access,
            'access_until': access_until,
            'password_hash': hash_password(password),
            'created_at': time.time(),
            'created_by': created_by,
            'last_login': None,
        }

        def mutate(data: dict) -> dict:
            users = self._users(data)
            users[user['id']] = user
            return user

        return await self.store.update(mutate)

    async def update(self, user_id: str, fields: dict) -> dict:
        allowed = {'name', 'role', 'active', 'access', 'access_until', 'password_hash'}
        changes = {key: value for key, value in fields.items() if key in allowed}

        def mutate(data: dict) -> dict:
            users = self._users(data)
            user = users.get(str(user_id))
            if user is None:
                raise AuthError('Пользователь не найден.')
            if 'role' in changes and changes['role'] not in ROLES:
                raise AuthError('Неизвестная роль.')
            if 'name' in changes:
                changes['name'] = clean_text(changes['name'], maximum=80) or user['login']
            user.update(changes)
            return user

        return await self.store.update(mutate)

    async def delete(self, user_id: str) -> None:
        def mutate(data: dict) -> None:
            users = self._users(data)
            if str(user_id) not in users:
                raise AuthError('Пользователь не найден.')
            del users[str(user_id)]

        await self.store.update(mutate)

    async def touch_login(self, user_id: str) -> None:
        def mutate(data: dict) -> None:
            user = self._users(data).get(str(user_id))
            if user:
                user['last_login'] = time.time()

        await self.store.update(mutate)

    async def authenticate(self, login: str, password: str) -> dict | None:
        user = await self.by_login(login)
        if not user or not user.get('active', True):
            # Still burn a hash so a missing login and a wrong password look alike.
            verify_password(password, hash_password('invalid-password-placeholder'))
            return None
        if not verify_password(password, user.get('password_hash', '')):
            return None
        await self.touch_login(user['id'])
        return await self.get(user['id'])


async def ensure_admin(users: UserStore, data_dir: Path, env_login: str, env_password: str) -> tuple[str, str, bool]:
    """Create the first administrator. Returns (login, password, generated)."""
    if await users.by_login(env_login):
        return env_login, '', False
    if await users.list():
        return env_login, '', False
    login = (env_login or 'admin').strip().lower()
    if not valid_login(login):
        login = 'admin'
    generated = False
    password = env_password or ''
    if not valid_password(password):
        password = generate_password(18)
        generated = True
    await users.create(login=login, password=password, name='Администратор', role='admin', access='active')
    if generated:
        secret_file = Path(data_dir) / 'initial-admin.txt'
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text(
            'Первичный администратор NektoBridge\n'
            f'Логин: {login}\nПароль: {password}\n'
            'Смените пароль после входа и удалите этот файл.\n',
            encoding='utf-8',
        )
        try:
            secret_file.chmod(0o600)
        except OSError:
            pass
    return login, password, generated


@dataclass
class Session:
    token: str
    user_id: str
    csrf: str
    created_at: float
    expires_at: float
    ip: str = ''
    user_agent: str = ''
    fields: dict = field(default_factory=dict)


class SessionStore:
    def __init__(self, ttl: int = 12 * 3600):
        self.ttl = ttl
        self.sessions: dict[str, Session] = {}

    def create(self, user_id: str, *, ip: str = '', user_agent: str = '', ttl: int | None = None) -> Session:
        now = time.time()
        session = Session(
            token=secrets.token_urlsafe(32),
            user_id=str(user_id),
            csrf=secrets.token_urlsafe(24),
            created_at=now,
            expires_at=now + (ttl or self.ttl),
            ip=ip,
            user_agent=user_agent[:300],
        )
        self.sessions[session.token] = session
        self.purge()
        return session

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        session = self.sessions.get(token)
        if session is None:
            return None
        if session.expires_at <= time.time():
            self.sessions.pop(token, None)
            return None
        return session

    def delete(self, token: str | None) -> None:
        if token:
            self.sessions.pop(token, None)

    def delete_user(self, user_id: str) -> None:
        for token, session in list(self.sessions.items()):
            if session.user_id == str(user_id):
                self.sessions.pop(token, None)

    def purge(self) -> None:
        now = time.time()
        for token, session in list(self.sessions.items()):
            if session.expires_at <= now:
                self.sessions.pop(token, None)


class InviteStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.store = JsonStore(self.path, {'version': 1, 'invites': {}})

    async def load(self) -> None:
        await self.store.load()

    async def create(self, *, created_by: str, role: str = 'viewer', note: str = '', days: int = 14) -> dict:
        if role not in ROLES:
            raise AuthError('Неизвестная роль.')
        invite = {
            'code': secrets.token_urlsafe(12).replace('-', '').replace('_', '')[:16],
            'role': role,
            'note': clean_text(note, maximum=160),
            'created_by': created_by,
            'created_at': time.time(),
            'expires_at': time.time() + max(1, min(int(days), 365)) * 86400,
            'used_by': None,
            'used_at': None,
            'revoked': False,
        }

        def mutate(data: dict) -> dict:
            data.setdefault('version', 1)
            data.setdefault('invites', {})[invite['code']] = invite
            return invite

        return await self.store.update(mutate)

    async def list(self) -> list[dict]:
        data = await self.store.read()
        invites = data.get('invites', {})
        return sorted(invites.values(), key=lambda item: item.get('created_at') or 0, reverse=True)

    async def redeem(self, code: str, user_id: str) -> dict:
        code = (code or '').strip()

        def mutate(data: dict) -> dict:
            invite = data.get('invites', {}).get(code)
            if invite is None:
                raise AuthError('Приглашение не найдено.')
            if invite.get('revoked'):
                raise AuthError('Приглашение отозвано.')
            if invite.get('used_by'):
                raise AuthError('Приглашение уже использовано.')
            if invite.get('expires_at', 0) <= time.time():
                raise AuthError('Срок действия приглашения истёк.')
            invite['used_by'] = str(user_id)
            invite['used_at'] = time.time()
            return invite

        return await self.store.update(mutate)

    async def revoke(self, code: str) -> None:
        def mutate(data: dict) -> None:
            invite = data.get('invites', {}).get((code or '').strip())
            if invite is None:
                raise AuthError('Приглашение не найдено.')
            invite['revoked'] = True

        await self.store.update(mutate)


class RateLimiter:
    """Sliding-window limiter keyed by an arbitrary string."""

    def __init__(self):
        self.events: dict[str, list[float]] = {}

    def allow(self, key: str, limit: int, window: int) -> bool:
        now = time.time()
        items = [stamp for stamp in self.events.get(key, []) if now - stamp < window]
        if len(items) >= limit:
            self.events[key] = items
            return False
        items.append(now)
        self.events[key] = items
        return True

    def reset(self, key: str) -> None:
        self.events.pop(key, None)
