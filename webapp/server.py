"""aiohttp web application for the NektoBridge control panel."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

from .access import ApplicationStore, AuditLog, SettingsStore, default_settings
from .audio import AudioHub
from .auth import (
    AuthError,
    InviteStore,
    RateLimiter,
    ROLE_RANK,
    ROLES,
    SessionStore,
    UserStore,
    clean_text,
    ensure_admin,
    generate_password,
    public_user,
    valid_login,
    valid_password,
)
from .bridge import BridgeBase, BridgeConfig, EventLog, create_bridge
from .store import JsonStore

log = logging.getLogger(__name__)

COOKIE = 'nekto_session'
SESSION_HEADER = 'X-CSRF-Token'
UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}

USERS = web.AppKey('users', UserStore)
SESSIONS = web.AppKey('sessions', SessionStore)
INVITES = web.AppKey('invites', InviteStore)
APPLICATIONS = web.AppKey('applications', ApplicationStore)
SETTINGS = web.AppKey('settings', SettingsStore)
AUDIT = web.AppKey('audit', AuditLog)
EVENTS = web.AppKey('events', EventLog)
BRIDGE = web.AppKey('bridge', BridgeBase)
AUDIO = web.AppKey('audio', AudioHub)
CONFIG = web.AppKey('config', object)
RATE = web.AppKey('rate', RateLimiter)
STATE_CLIENTS = web.AppKey('state_clients', set)
BOOT = web.AppKey('boot', dict)
USER = 'nekto_user'
SESSION = 'nekto_session'
VERSION = '1.0.0'


@dataclass
class Config:
    root: Path
    data_dir: Path
    static_dir: Path
    recordings_dir: Path
    host: str = '0.0.0.0'
    port: int = 3000
    mode: str = 'demo'
    browser_count: int = 2
    private: bool = True
    open_sites: bool = True
    start_timeout: float = 600.0
    secure_cookies: bool = False
    session_ttl: int = 12 * 3600
    open_registration: bool = False
    admin_login: str = 'admin'
    admin_password: str = ''
    public_origin: str = ''
    trust_proxy: bool = False

    @classmethod
    def from_env(cls, root: Path) -> 'Config':
        def flag(name: str, default: bool = False) -> bool:
            value = os.getenv(name)
            if value is None:
                return default
            return value.strip().lower() in ('1', 'true', 'yes', 'on')

        data_dir = Path(os.getenv('WEB_DATA_DIR') or (root / 'data' / 'web'))
        return cls(
            root=root,
            data_dir=data_dir,
            static_dir=Path(__file__).resolve().parent / 'static',
            recordings_dir=Path(os.getenv('WEB_RECORDINGS_DIR') or (root / 'recordings' / 'web')),
            host=os.getenv('WEB_HOST', '0.0.0.0'),
            port=int(os.getenv('WEB_PORT', '3000')),
            mode=os.getenv('WEB_MODE', 'demo').strip().lower(),
            browser_count=max(1, min(int(os.getenv('WEB_BROWSER_COUNT', '2')), 5)),
            private=flag('WEB_PRIVATE_BROWSERS', True),
            open_sites=flag('WEB_OPEN_SITES', True),
            start_timeout=float(os.getenv('WEB_START_TIMEOUT', '600')),
            secure_cookies=flag('WEB_SECURE_COOKIES', False),
            session_ttl=int(os.getenv('WEB_SESSION_TTL', str(12 * 3600))),
            open_registration=flag('WEB_OPEN_REGISTRATION', False),
            admin_login=os.getenv('WEB_ADMIN_LOGIN', 'admin').strip() or 'admin',
            admin_password=os.getenv('WEB_ADMIN_PASSWORD', ''),
            public_origin=os.getenv('WEB_PUBLIC_ORIGIN', '').strip().rstrip('/'),
            trust_proxy=flag('WEB_TRUST_PROXY', False),
        )


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def json_response(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda value: json.dumps(value, ensure_ascii=False))


def api_error(status: int, message: str) -> web.Response:
    return json_response({'error': message}, status=status)


def request_ip(request: web.Request) -> str:
    config: Config = request.app[CONFIG]
    if config.trust_proxy:
        forwarded = request.headers.get('X-Forwarded-For', '')
        if forwarded:
            return forwarded.split(',', 1)[0].strip()[:80]
        real = request.headers.get('X-Real-IP', '')
        if real:
            return real.strip()[:80]
    return (request.remote or '')[:80]


def request_hosts(request: web.Request) -> set[str]:
    """Hosts allowed as Origin, including a reverse proxy's forwarded host."""
    config: Config = request.app[CONFIG]
    hosts = {request.host}
    if config.trust_proxy:
        for header in ('X-Forwarded-Host', 'X-Original-Host'):
            value = request.headers.get(header, '')
            if value:
                hosts.add(value.split(',', 1)[0].strip())
    if config.public_origin:
        hosts.add(urlsplit(config.public_origin).netloc)
    return {host for host in hosts if host}


def is_https(request: web.Request) -> bool:
    config: Config = request.app[CONFIG]
    if config.secure_cookies:
        return True
    if config.trust_proxy:
        proto = request.headers.get('X-Forwarded-Proto', '').split(',', 1)[0].strip().lower()
        if proto:
            return proto == 'https'
    return request.scheme == 'https'


async def read_json(request: web.Request, limit: int = 64 * 1024) -> dict:
    if request.content_length and request.content_length > limit:
        raise ApiError(413, 'Слишком большой запрос.')
    if request.content_type != 'application/json':
        raise ApiError(415, 'Ожидается JSON.')
    try:
        data = await request.json(loads=json.loads)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, 'Некорректный JSON.')
    if not isinstance(data, dict):
        raise ApiError(400, 'Ожидается JSON-объект.')
    return data


def role_at_least(user: dict, role: str) -> bool:
    return ROLE_RANK.get(user.get('role'), 0) >= ROLE_RANK.get(role, 99)


def access_active(user: dict) -> bool:
    if user.get('access') != 'active':
        return False
    until = user.get('access_until')
    return not (until and float(until) <= time.time())


def require_role(request: web.Request, role: str = 'operator') -> dict:
    user = request.get(USER)
    if not user:
        raise ApiError(401, 'Требуется вход.')
    if not role_at_least(user, role):
        raise ApiError(403, 'Недостаточно прав.')
    return user


def require_csrf(request: web.Request) -> None:
    session = request.get(SESSION)
    header = request.headers.get(SESSION_HEADER, '')
    if not session or not header or not hmac.compare_digest(header, session.csrf):
        raise ApiError(403, 'Неверный CSRF-токен. Обновите страницу.')
    origin = request.headers.get('Origin')
    if origin:
        if urlsplit(origin).netloc not in request_hosts(request):
            raise ApiError(403, 'Запрос с чужого источника отклонён.')


def audit(request: web.Request, action: str, *, target: str = '', detail: str = '') -> None:
    user = request.get(USER) or {}
    request.app[AUDIT].add(
        actor=user.get('login') or 'guest',
        action=action,
        target=target,
        detail=detail,
        ip=request_ip(request),
    )


def is_public(path: str) -> bool:
    if path in ('/', '/health', '/favicon.ico', '/favicon.svg'):
        return True
    if path.startswith('/static/'):
        return True
    return path in (
        '/api/public',
        '/api/auth/login',
        '/api/auth/register',
        '/api/applications',
    )


def session_cookie(request: web.Request, response: web.Response, token: str, max_age: int) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        samesite='Lax',
        secure=is_https(request),
        path='/',
    )


@web.middleware
async def security_headers(request: web.Request, handler):
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        response = exc
    if isinstance(response, web.WebSocketResponse):
        return response
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    response.headers.setdefault('Permissions-Policy', 'camera=(), geolocation=(), payment=()')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault(
        'Content-Security-Policy',
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'sha256-BeYdYmdt/tj66F1S+skjiynl04J/4f5ENwiLrRkaNNw='; connect-src 'self' ws: wss:; media-src 'self' blob:; "
        "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    )
    if request.path.startswith('/api/'):
        response.headers.setdefault('Cache-Control', 'no-store')
    return response


@web.middleware
async def error_middleware(request: web.Request, handler):
    try:
        return await handler(request)
    except ApiError as exc:
        return api_error(exc.status, exc.message)
    except web.HTTPException as exc:
        if request.path.startswith('/api/'):
            return api_error(exc.status, exc.reason or 'Ошибка запроса.')
        raise
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.exception('Web request failed: %s %s', request.method, request.path)
        if request.path.startswith('/api/'):
            return api_error(500, 'Внутренняя ошибка сервера.')
        raise


@web.middleware
async def auth_middleware(request: web.Request, handler):
    token = request.cookies.get(COOKIE)
    sessions: SessionStore = request.app[SESSIONS]
    session = sessions.get(token)
    user = None
    if session is not None:
        user = await request.app[USERS].get(session.user_id)
        if user is None or not user.get('active', True):
            sessions.delete(token)
            session = None
            user = None
    request[SESSION] = session
    request[USER] = user

    path = request.path
    if path.startswith('/api/') and not is_public(path):
        if user is None:
            raise ApiError(401, 'Требуется вход.')
        if not access_active(user):
            if path not in ('/api/auth/me', '/api/auth/logout', '/api/auth/password'):
                raise ApiError(403, 'Доступ приостановлен. Обратитесь к администратору.')
        if request.method in UNSAFE:
            require_csrf(request)
    return await handler(request)


def build_bridge_state(app: web.Application) -> dict:
    bridge: BridgeBase = app[BRIDGE]
    hub: AudioHub = app[AUDIO]
    settings: SettingsStore = app[SETTINGS]
    state = bridge.state()
    state.update({
        'server_time': time.time(),
        'monitor_level': round(hub.monitor_level, 4),
        'mic_level': round(hub.mic_level, 4),
        'recording': hub.recording_state(),
        'online': len(app[STATE_CLIENTS]),
        'version': VERSION,
    })
    return state


def full_state(app: web.Application, user: dict, session) -> dict:
    state = build_bridge_state(app)
    state['user'] = public_user(user)
    state['csrf'] = session.csrf if session else ''
    state['session_expires'] = session.expires_at if session else None
    state['permissions'] = {
        'control': role_at_least(user, 'operator'),
        'admin': role_at_least(user, 'admin'),
    }
    return state


def schedule_broadcast(app: web.Application, payload: dict | None = None) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(broadcast(app, payload), name='web-state-broadcast')


async def broadcast(app: web.Application, payload: dict | None = None) -> None:
    clients = list(app[STATE_CLIENTS])
    if not clients:
        return
    data = payload or {'type': 'state', 'state': build_bridge_state(app)}
    await asyncio.gather(*(client.send_json(data) for client in clients), return_exceptions=True)


class StateClient:
    def __init__(self, ws: web.WebSocketResponse):
        self.ws = ws
        self.lock = asyncio.Lock()

    async def send_json(self, data: dict) -> None:
        if self.ws.closed:
            return
        async with self.lock:
            if self.ws.closed:
                return
            await self.ws.send_json(data, dumps=lambda value: json.dumps(value, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Handlers: public
# ---------------------------------------------------------------------------


async def handle_index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(request.app[CONFIG].static_dir / 'index.html')


async def handle_favicon(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(request.app[CONFIG].static_dir / 'favicon.svg')


async def handle_health(request: web.Request) -> web.Response:
    app = request.app
    bridge = app[BRIDGE]
    started = app[BOOT].get('started_at') or time.time()
    return json_response({
        'ok': True,
        'version': VERSION,
        'mode': bridge.mode,
        'running': bridge.running,
        'connections': len(app[STATE_CLIENTS]),
        'uptime': round(time.time() - started, 1),
        'time': time.time(),
    })


async def handle_public(request: web.Request) -> web.Response:
    app = request.app
    settings = await app[SETTINGS].get()
    stats = await app[APPLICATIONS].stats()
    users = await app[USERS].list()
    bridge = app[BRIDGE]
    return json_response({
        'site': await app[SETTINGS].public(),
        'open_registration': bool(settings.get('open_registration') or app[CONFIG].open_registration),
        'stats': {
            'users': len(users),
            'legs': bridge.browser_count,
            'applications': stats,
        },
    })


async def handle_application_create(request: web.Request) -> web.Response:
    app = request.app
    ip = request_ip(request)
    if not app[RATE].allow('application:' + ip, 3, 3600):
        raise ApiError(429, 'Слишком много заявок. Попробуйте позже.')
    settings = await app[SETTINGS].get()
    if not settings.get('features', {}).get('applications', True):
        raise ApiError(403, 'Приём заявок временно закрыт.')
    data = await read_json(request)
    try:
        application = await app[APPLICATIONS].create(
            name=data.get('name', ''),
            contact=data.get('contact', ''),
            message=data.get('message', ''),
            user_id=(request.get(USER) or {}).get('id'),
            ip=ip,
        )
    except AuthError as exc:
        raise ApiError(400, str(exc))
    app[AUDIT].add(actor='guest', action='application.create', target=application['id'], detail=application['contact'], ip=ip)
    return json_response({'ok': True, 'id': application['id'], 'number': application['number']}, status=201)


# ---------------------------------------------------------------------------
# Handlers: auth
# ---------------------------------------------------------------------------


async def handle_login(request: web.Request) -> web.Response:
    app = request.app
    ip = request_ip(request)
    if not app[RATE].allow('login:' + ip, 12, 900):
        raise ApiError(429, 'Слишком много попыток входа. Подождите 15 минут.')
    data = await read_json(request)
    login = str(data.get('login') or '').strip()
    password = str(data.get('password') or '')
    remember = bool(data.get('remember'))
    user = await app[USERS].authenticate(login, password)
    if user is None:
        app[AUDIT].add(actor=login or 'guest', action='auth.login.failed', ip=ip)
        raise ApiError(401, 'Неверный логин или пароль.')
    if not access_active(user):
        app[AUDIT].add(actor=user['login'], action='auth.login.blocked', ip=ip)
        raise ApiError(403, 'Доступ приостановлен. Обратитесь к администратору.')
    ttl = 30 * 86400 if remember else app[CONFIG].session_ttl
    session = app[SESSIONS].create(user['id'], ip=ip, user_agent=request.headers.get('User-Agent', ''), ttl=ttl)
    response = json_response({'user': public_user(user), 'csrf': session.csrf, 'expires': session.expires_at})
    session_cookie(request, response, session.token, ttl)
    app[AUDIT].add(actor=user['login'], action='auth.login', ip=ip)
    schedule_broadcast(app)
    return response


async def handle_register(request: web.Request) -> web.Response:
    app = request.app
    ip = request_ip(request)
    if not app[RATE].allow('register:' + ip, 6, 3600):
        raise ApiError(429, 'Слишком много попыток регистрации.')
    data = await read_json(request)
    login = str(data.get('login') or '').strip().lower()
    password = str(data.get('password') or '')
    name = str(data.get('name') or '')
    invite_code = str(data.get('invite') or '').strip()
    settings = await app[SETTINGS].get()
    open_registration = bool(settings.get('open_registration') or app[CONFIG].open_registration)
    if not open_registration and not invite_code:
        raise ApiError(403, 'Регистрация только по приглашению. Оставьте заявку на доступ.')
    if not valid_login(login):
        raise ApiError(400, 'Логин: 3–32 символа, только латиница, цифры, точка, дефис и подчёркивание.')
    if not valid_password(password):
        raise ApiError(400, 'Пароль должен содержать от 10 символов.')
    role = 'viewer'
    invite = None
    if invite_code:
        invites = await app[INVITES].list()
        invite = next((item for item in invites if item.get('code') == invite_code), None)
        if invite is None:
            raise ApiError(400, 'Приглашение не найдено.')
        role = invite.get('role') if invite.get('role') in ROLES else 'viewer'
    try:
        user = await app[USERS].create(login=login, password=password, name=name, role=role, access='active')
    except AuthError as exc:
        raise ApiError(400, str(exc))
    if invite_code:
        try:
            await app[INVITES].redeem(invite_code, user['id'])
        except AuthError as exc:
            await app[USERS].delete(user['id'])
            raise ApiError(400, str(exc))
    session = app[SESSIONS].create(user['id'], ip=ip, user_agent=request.headers.get('User-Agent', ''), ttl=app[CONFIG].session_ttl)
    response = json_response({'user': public_user(user), 'csrf': session.csrf, 'expires': session.expires_at}, status=201)
    session_cookie(request, response, session.token, app[CONFIG].session_ttl)
    app[AUDIT].add(actor=user['login'], action='auth.register', detail='invite' if invite_code else 'open', ip=ip)
    schedule_broadcast(app)
    return response


async def handle_logout(request: web.Request) -> web.Response:
    session = request.get(SESSION)
    if session:
        request.app[SESSIONS].delete(session.token)
        audit(request, 'auth.logout')
    response = json_response({'ok': True})
    response.del_cookie(COOKIE, path='/')
    schedule_broadcast(request.app)
    return response


async def handle_me(request: web.Request) -> web.Response:
    user = request.get(USER)
    session = request.get(SESSION)
    return json_response({
        'user': public_user(user),
        'csrf': session.csrf if session else '',
        'expires': session.expires_at if session else None,
    })


async def handle_password(request: web.Request) -> web.Response:
    app = request.app
    user = request.get(USER)
    session = request.get(SESSION)
    data = await read_json(request)
    current = str(data.get('current') or '')
    new = str(data.get('password') or '')
    if not valid_password(new):
        raise ApiError(400, 'Новый пароль должен содержать от 10 символов.')
    stored = await app[USERS].get(user['id'])
    from .auth import verify_password, hash_password
    if not stored or not verify_password(current, stored.get('password_hash', '')):
        raise ApiError(403, 'Текущий пароль неверен.')
    await app[USERS].update(user['id'], {'password_hash': hash_password(new)})
    app[SESSIONS].delete_user(user['id'])
    fresh = app[SESSIONS].create(user['id'], ip=request_ip(request), user_agent=request.headers.get('User-Agent', ''), ttl=app[CONFIG].session_ttl)
    response = json_response({'ok': True, 'csrf': fresh.csrf})
    session_cookie(request, response, fresh.token, app[CONFIG].session_ttl)
    app[AUDIT].add(actor=user['login'], action='auth.password', ip=request_ip(request))
    return response


# ---------------------------------------------------------------------------
# Handlers: state, logs, recordings
# ---------------------------------------------------------------------------


async def handle_state(request: web.Request) -> web.Response:
    return json_response(full_state(request.app, request[USER], request.get(SESSION)))


async def handle_logs(request: web.Request) -> web.Response:
    try:
        after = int(request.query.get('after', '0'))
    except ValueError:
        after = 0
    limit = min(max(int(request.query.get('limit', '150')), 1), 500)
    entries = [entry for entry in request.app[EVENTS].recent(500) if entry['id'] > after]
    return json_response({'entries': entries[-limit:], 'last': entries[-1]['id'] if entries else after})


async def handle_recordings(request: web.Request) -> web.Response:
    return json_response({'recordings': request.app[AUDIO].list_recordings()})


async def handle_recording_file(request: web.Request) -> web.StreamResponse:
    name = request.match_info['name']
    try:
        path = request.app[AUDIO].recording_path(name)
    except ValueError as exc:
        raise ApiError(404, str(exc))
    headers = {
        'Content-Type': 'audio/wav',
        'Content-Disposition': f'inline; filename="{name}"',
        'Accept-Ranges': 'bytes',
        'Cache-Control': 'no-store',
    }
    range_header = request.headers.get('Range', '')
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', range_header.strip())
    if match:
        size = path.stat().st_size
        start = int(match.group(1) or 0)
        end = int(match.group(2)) if match.group(2) else size - 1
        if start >= size or end < start:
            raise ApiError(416, 'Некорректный диапазон.')
        end = min(end, size - 1)
        with path.open('rb') as handle:
            handle.seek(start)
            body = handle.read(end - start + 1)
        headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        headers['Content-Length'] = str(len(body))
        return web.Response(status=206, body=body, headers=headers)
    return web.FileResponse(path, headers=headers)


async def handle_recording_download(request: web.Request) -> web.StreamResponse:
    """Force download of a recording file (attachment instead of inline)."""
    require_role(request, 'operator')
    name = request.match_info['name']
    try:
        path = request.app[AUDIO].recording_path(name)
    except ValueError as exc:
        raise ApiError(404, str(exc))
    return web.FileResponse(
        path,
        headers={
            'Content-Type': 'audio/wav',
            'Content-Disposition': f'attachment; filename="{name}"',
            'Cache-Control': 'no-store',
        },
    )


async def handle_recording_delete(request: web.Request) -> web.Response:
    require_role(request, 'operator')
    name = request.match_info['name']
    try:
        request.app[AUDIO].delete_recording(name)
    except ValueError as exc:
        raise ApiError(404, str(exc))
    audit(request, 'recording.delete', target=name)
    return json_response({'ok': True})


# ---------------------------------------------------------------------------
# Handlers: bridge and legs
# ---------------------------------------------------------------------------


async def handle_bridge_action(request: web.Request) -> web.Response:
    require_role(request, 'operator')
    action = request.match_info['action']
    bridge = request.app[BRIDGE]
    try:
        if action == 'start':
            await bridge.start()
        elif action == 'stop':
            await bridge.stop()
        elif action == 'restart':
            await bridge.restart()
        elif action == 'monitor':
            data = await read_json(request)
            bridge.set_monitor(bool(data.get('enabled', True)))
        elif action == 'microphone':
            data = await read_json(request)
            enabled = bool(data.get('enabled', True))
            if enabled:
                settings = await request.app[SETTINGS].get()
                if not settings.get('features', {}).get('microphone', True):
                    raise ApiError(403, 'Микрофон отключён в настройках сайта.')
            bridge.set_microphone(enabled)
        else:
            raise ApiError(404, 'Неизвестное действие.')
    except ValueError as exc:
        raise ApiError(409, str(exc))
    audit(request, 'bridge.' + action)
    schedule_broadcast(request.app)
    return json_response({'ok': True, 'state': build_bridge_state(request.app)})


async def handle_leg_action(request: web.Request) -> web.Response:
    require_role(request, 'operator')
    index = int(request.match_info['index'])
    action = request.match_info['action']
    bridge = request.app[BRIDGE]
    try:
        bridge.leg(index)
    except ValueError as exc:
        raise ApiError(404, str(exc))
    try:
        if action == 'enable':
            data = await read_json(request)
            await bridge.set_leg_enabled(index, bool(data.get('enabled', True)))
        elif action == 'search':
            await bridge.find_partner(index)
        elif action == 'next':
            await bridge.next_partner(index)
        elif action == 'disconnect':
            await bridge.disconnect_partner(index)
        else:
            raise ApiError(404, 'Неизвестное действие.')
    except ValueError as exc:
        raise ApiError(409, str(exc))
    except RuntimeError as exc:
        raise ApiError(409, str(exc) or 'Действие не выполнено.')
    audit(request, f'leg.{action}', target=str(index + 1))
    schedule_broadcast(request.app)
    return json_response({'ok': True, 'state': build_bridge_state(request.app)})


async def handle_leg_settings(request: web.Request) -> web.Response:
    require_role(request, 'operator')
    index = int(request.match_info['index'])
    bridge = request.app[BRIDGE]
    try:
        bridge.leg(index)
        if request.method == 'GET':
            groups = await bridge.prepare_settings(index)
        else:
            data = await read_json(request)
            values = data.get('values') or {}
            if not isinstance(values, dict):
                raise ApiError(400, 'Ожидается объект values.')
            await bridge.apply_settings(index, values)
            groups = await bridge.prepare_settings(index)
    except ValueError as exc:
        raise ApiError(409, str(exc))
    except RuntimeError as exc:
        raise ApiError(409, str(exc) or 'Настройки недоступны.')
    if request.method != 'GET':
        audit(request, 'leg.settings', target=str(index + 1))
    return json_response({'ok': True, 'groups': groups})


async def handle_proxy_stats(request: web.Request) -> web.Response:
    """Get proxy statistics for all browsers."""
    require_role(request, 'operator')
    bridge = request.app[BRIDGE]
    if hasattr(bridge, 'get_proxy_stats'):
        stats = bridge.get_proxy_stats()
        return json_response({'ok': True, 'proxies': stats})
    return json_response({'ok': True, 'proxies': {}})


async def handle_proxy_action(request: web.Request) -> web.Response:
    """Handle proxy actions (rotate, etc.)."""
    require_role(request, 'operator')
    action = request.match_info['action']
    bridge = request.app[BRIDGE]
    
    if not hasattr(bridge, 'rotate_proxy'):
        raise ApiError(404, 'Proxy management not available')
    
    try:
        if action == 'rotate':
            data = await read_json(request)
            browser_index = int(data.get('browser_index', 0))
            result = await bridge.rotate_proxy(browser_index)
            audit(request, 'proxy.rotate', target=str(browser_index + 1))
            return json_response({'ok': True, **result})
        elif action == 'stats':
            stats = bridge.get_proxy_stats()
            return json_response({'ok': True, 'proxies': stats})
        else:
            raise ApiError(404, 'Неизвестное действие прокси.')
    except ValueError as exc:
        raise ApiError(409, str(exc))
    except RuntimeError as exc:
        raise ApiError(409, str(exc) or 'Действие не выполнено.')


async def handle_recording_action(request: web.Request) -> web.Response:
    require_role(request, 'operator')
    action = request.match_info['action']
    hub = request.app[AUDIO]
    try:
        if action == 'start':
            settings = await request.app[SETTINGS].get()
            if not settings.get('features', {}).get('recording', True):
                raise ApiError(403, 'Запись отключена в настройках сайта.')
            data = await read_json(request) if request.content_length else {}
            label = re.sub(r'[^A-Za-z0-9_-]', '', str(data.get('label') or 'web'))[:24] or 'web'
            info = hub.start_recording(label)
            audit(request, 'recording.start', target=info['name'])
        elif action == 'stop':
            info = hub.stop_recording()
            audit(request, 'recording.stop', target=info['name'])
        else:
            raise ApiError(404, 'Неизвестное действие.')
    except ValueError as exc:
        raise ApiError(409, str(exc))
    schedule_broadcast(request.app)
    return json_response({'ok': True, 'recording': info, 'state': build_bridge_state(request.app)})


# ---------------------------------------------------------------------------
# Handlers: admin
# ---------------------------------------------------------------------------


async def handle_my_applications(request: web.Request) -> web.Response:
    user = request[USER]
    items = await request.app[APPLICATIONS].list(user_id=user['id'])
    return json_response({'applications': items})


async def handle_admin_users(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    users = await request.app[USERS].list()
    return json_response({'users': [public_user(user) for user in users]})


async def handle_admin_user_create(request: web.Request) -> web.Response:
    admin = require_role(request, 'admin')
    data = await read_json(request)
    login = str(data.get('login') or '').strip().lower()
    password = str(data.get('password') or '') or generate_password(16)
    name = str(data.get('name') or '')
    role = str(data.get('role') or 'viewer')
    try:
        user = await request.app[USERS].create(login=login, password=password, name=name, role=role, access='active', created_by=admin['id'])
    except AuthError as exc:
        raise ApiError(400, str(exc))
    audit(request, 'user.create', target=user['login'], detail=role)
    schedule_broadcast(request.app)
    return json_response({'user': public_user(user), 'password': password}, status=201)


async def handle_admin_user_update(request: web.Request) -> web.Response:
    admin = require_role(request, 'admin')
    user_id = request.match_info['id']
    data = await read_json(request)
    target = await request.app[USERS].get(user_id)
    if target is None:
        raise ApiError(404, 'Пользователь не найден.')
    changes = {}
    for key in ('name', 'role', 'active', 'access', 'access_until'):
        if key in data:
            changes[key] = data[key]
    if 'role' in changes and changes['role'] not in ROLES:
        raise ApiError(400, 'Неизвестная роль.')
    if target.get('role') == 'admin' and (changes.get('role', 'admin') != 'admin' or changes.get('active', True) is False):
        if await request.app[USERS].count_admins() <= 1:
            raise ApiError(400, 'Нельзя отключить последнего администратора.')
    if target['id'] == admin['id'] and changes.get('active', True) is False:
        raise ApiError(400, 'Нельзя отключить собственную учётную запись.')
    try:
        user = await request.app[USERS].update(user_id, changes)
    except AuthError as exc:
        raise ApiError(400, str(exc))
    if changes.get('active') is False or {'role', 'access', 'access_until'} & changes.keys():
        request.app[SESSIONS].delete_user(user_id)
    audit(request, 'user.update', target=user['login'], detail=json.dumps(changes, ensure_ascii=False))
    schedule_broadcast(request.app)
    return json_response({'user': public_user(user)})


async def handle_admin_user_delete(request: web.Request) -> web.Response:
    admin = require_role(request, 'admin')
    user_id = request.match_info['id']
    target = await request.app[USERS].get(user_id)
    if target is None:
        raise ApiError(404, 'Пользователь не найден.')
    if target['id'] == admin['id']:
        raise ApiError(400, 'Нельзя удалить собственную учётную запись.')
    if target.get('role') == 'admin' and await request.app[USERS].count_admins() <= 1:
        raise ApiError(400, 'Нельзя удалить последнего администратора.')
    await request.app[USERS].delete(user_id)
    request.app[SESSIONS].delete_user(user_id)
    audit(request, 'user.delete', target=target['login'])
    schedule_broadcast(request.app)
    return json_response({'ok': True})


async def handle_admin_user_password(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    user_id = request.match_info['id']
    target = await request.app[USERS].get(user_id)
    if target is None:
        raise ApiError(404, 'Пользователь не найден.')
    password = generate_password(16)
    from .auth import hash_password
    await request.app[USERS].update(user_id, {'password_hash': hash_password(password)})
    request.app[SESSIONS].delete_user(user_id)
    audit(request, 'user.password.reset', target=target['login'])
    return json_response({'ok': True, 'password': password})


async def handle_admin_invites(request: web.Request) -> web.Response:
    admin = require_role(request, 'admin')
    if request.method == 'GET':
        return json_response({'invites': await request.app[INVITES].list()})
    data = await read_json(request)
    try:
        invite = await request.app[INVITES].create(
            created_by=admin['id'],
            role=str(data.get('role') or 'viewer'),
            note=str(data.get('note') or ''),
            days=int(data.get('days') or 14),
        )
    except (AuthError, ValueError) as exc:
        raise ApiError(400, str(exc))
    audit(request, 'invite.create', target=invite['code'], detail=invite['role'])
    return json_response({'invite': invite}, status=201)


async def handle_admin_invite_delete(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    code = request.match_info['code']
    try:
        await request.app[INVITES].revoke(code)
    except AuthError as exc:
        raise ApiError(404, str(exc))
    audit(request, 'invite.revoke', target=code)
    return json_response({'ok': True})


async def handle_admin_applications(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    status = request.query.get('status') or None
    if status not in (None, 'pending', 'approved', 'rejected'):
        raise ApiError(400, 'Неизвестный статус.')
    items = await request.app[APPLICATIONS].list(status=status)
    return json_response({'applications': items, 'stats': await request.app[APPLICATIONS].stats()})


async def handle_admin_application_decide(request: web.Request) -> web.Response:
    admin = require_role(request, 'admin')
    application_id = request.match_info['id']
    action = request.match_info['action']
    application = await request.app[APPLICATIONS].get(application_id)
    if application is None:
        raise ApiError(404, 'Заявка не найдена.')
    data = await read_json(request) if request.content_length else {}
    if action == 'approve':
        role = str(data.get('role') or 'viewer')
        if role not in ROLES:
            raise ApiError(400, 'Неизвестная роль.')
        days = max(1, min(int(data.get('days') or 14), 365))
        invite = await request.app[INVITES].create(created_by=admin['id'], role=role, note=f'Заявка #{application["number"]}', days=days)
        updated = await request.app[APPLICATIONS].decide(application_id, status='approved', decided_by=admin['id'], reason=str(data.get('reason') or ''), invite=invite)
        audit(request, 'application.approve', target=application_id, detail=invite['code'])
        return json_response({'application': updated, 'invite': invite})
    if action == 'reject':
        updated = await request.app[APPLICATIONS].decide(application_id, status='rejected', decided_by=admin['id'], reason=str(data.get('reason') or ''))
        audit(request, 'application.reject', target=application_id)
        return json_response({'application': updated})
    raise ApiError(404, 'Неизвестное действие.')


async def handle_admin_audit(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    return json_response({'entries': request.app[AUDIT].recent(300)})


async def handle_admin_settings(request: web.Request) -> web.Response:
    require_role(request, 'admin')
    if request.method == 'GET':
        return json_response({'settings': await request.app[SETTINGS].get()})
    data = await read_json(request)
    allowed = {
        'site_name', 'tagline', 'description', 'support_contact', 'access_note',
        'announcement', 'open_registration', 'registration_note', 'features', 'links',
    }
    changes = {key: value for key, value in data.items() if key in allowed}
    if 'site_name' in changes:
        changes['site_name'] = clean_text(changes['site_name'], minimum=1, maximum=60)
    for key, limit in (('tagline', 140), ('description', 1200), ('support_contact', 140), ('access_note', 400), ('announcement', 600), ('registration_note', 400)):
        if key in changes:
            changes[key] = clean_text(changes[key], maximum=limit)
    if 'open_registration' in changes:
        changes['open_registration'] = bool(changes['open_registration'])
    if 'features' in changes:
        features = changes['features'] if isinstance(changes['features'], dict) else {}
        changes['features'] = {key: bool(features.get(key, False)) for key in ('recording', 'applications', 'microphone', 'multi_leg')}
    if 'links' in changes:
        links = changes['links'] if isinstance(changes['links'], dict) else {}
        changes['links'] = {key: clean_text(links.get(key, ''), maximum=200) for key in ('telegram', 'email')}
    settings = await request.app[SETTINGS].update(changes)
    audit(request, 'settings.update', detail=', '.join(sorted(changes)))
    schedule_broadcast(request.app)
    return json_response({'settings': settings})


# ---------------------------------------------------------------------------
# WebSockets
# ---------------------------------------------------------------------------


def websocket_allowed(request: web.Request) -> bool:
    origin = request.headers.get('Origin')
    if not origin:
        return True
    return urlsplit(origin).netloc in request_hosts(request)


async def handle_state_ws(request: web.Request) -> web.StreamResponse:
    if not websocket_allowed(request):
        raise ApiError(403, 'Чужой Origin.')
    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=64 * 1024)
    await ws.prepare(request)
    client = StateClient(ws)
    request.app[STATE_CLIENTS].add(client)
    try:
        await client.send_json({'type': 'state', 'state': full_state(request.app, request[USER], request.get(SESSION))})
        await client.send_json({'type': 'logs', 'entries': request.app[EVENTS].recent(120)})
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    payload = json.loads(message.data)
                except ValueError:
                    continue
                if payload.get('type') == 'ping':
                    await client.send_json({'type': 'pong', 'time': time.time()})
                elif payload.get('type') == 'refresh':
                    await client.send_json({'type': 'state', 'state': full_state(request.app, request[USER], request.get(SESSION))})
            elif message.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
    finally:
        request.app[STATE_CLIENTS].discard(client)
    return ws


async def handle_audio_ws(request: web.Request) -> web.StreamResponse:
    if not websocket_allowed(request):
        raise ApiError(403, 'Чужой Origin.')
    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=64 * 1024)
    await ws.prepare(request)
    hub: AudioHub = request.app[AUDIO]
    user = request[USER]
    settings = await request.app[SETTINGS].get()
    can_speak = role_at_least(user, 'operator') and bool(settings.get('features', {}).get('microphone', True))
    client = await hub.register(ws, int(user['id'][:8], 16) % 2_000_000_000)
    if not can_speak:
        client.microphone = False
    try:
        async for message in ws:
            if message.type == WSMsgType.BINARY:
                if can_speak:
                    hub.feed_mic(client.user_id, message.data)
            elif message.type == WSMsgType.TEXT:
                try:
                    payload = json.loads(message.data)
                except ValueError:
                    continue
                if payload.get('type') == 'monitor':
                    client.monitor = bool(payload.get('enabled', True))
                elif payload.get('type') == 'mic':
                    client.microphone = bool(payload.get('enabled', True))
                elif payload.get('type') == 'ping':
                    await ws.send_json({'type': 'pong', 'time': time.time()})
            elif message.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break
    finally:
        await hub.unregister(client)
    return ws


async def handle_api_not_found(request: web.Request) -> web.Response:
    raise ApiError(404, 'Метод API не найден.')


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


async def _startup(app: web.Application) -> None:
    config: Config = app[CONFIG]
    users: UserStore = app[USERS]
    await users.load()
    await app[INVITES].load()
    await app[APPLICATIONS].load()
    await app[SETTINGS].load()
    login, password, generated = await ensure_admin(users, config.data_dir, config.admin_login, config.admin_password)
    app[BOOT]['admin_login'] = login
    if generated:
        app[BOOT]['admin_password'] = password
        log.warning('=' * 72)
        log.warning('Создан администратор веб-панели')
        log.warning('Логин:  %s', login)
        log.warning('Пароль: %s', password)
        log.warning('Пароль сохранён в %s', config.data_dir / 'initial-admin.txt')
        log.warning('=' * 72)
    bridge: BridgeBase = app[BRIDGE]
    bridge.set_on_change(lambda: schedule_broadcast(app))
    app[EVENTS].subscribe(lambda entry: schedule_broadcast(app, {'type': 'log', 'entry': entry}))
    await app[AUDIO].start()
    app[BOOT]['started_at'] = time.time()

    async def ticker() -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                await broadcast(app)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

    app[BOOT]['ticker'] = asyncio.create_task(ticker(), name='web-state-ticker')


async def _cleanup(app: web.Application) -> None:
    ticker = app[BOOT].get('ticker')
    if ticker:
        ticker.cancel()
        await asyncio.gather(ticker, return_exceptions=True)
    for client in list(app[STATE_CLIENTS]):
        try:
            await client.ws.close()
        except Exception:
            pass
    app[STATE_CLIENTS].clear()
    await app[AUDIO].stop()
    await app[BRIDGE].close()


def create_app(config: Config | None = None) -> web.Application:
    root = Path(__file__).resolve().parent.parent
    config = config or Config.from_env(root)
    config.data_dir.mkdir(parents=True, exist_ok=True)

    events = EventLog(path=config.data_dir / 'events.jsonl')
    app = web.Application(middlewares=[error_middleware, security_headers, auth_middleware], client_max_size=2 * 1024 * 1024)
    app[CONFIG] = config
    app[USERS] = UserStore(config.data_dir / 'users.json')
    app[SESSIONS] = SessionStore(config.session_ttl)
    app[INVITES] = InviteStore(config.data_dir / 'invites.json')
    app[APPLICATIONS] = ApplicationStore(config.data_dir / 'applications.json')
    app[SETTINGS] = SettingsStore(config.data_dir / 'settings.json')
    app[AUDIT] = AuditLog(config.data_dir / 'audit.jsonl')
    app[EVENTS] = events
    app[RATE] = RateLimiter()
    app[STATE_CLIENTS] = set()
    app[BOOT] = {}

    async def make_bridge() -> None:
        bridge = await create_bridge(
            BridgeConfig(
                mode=config.mode,
                browser_count=config.browser_count,
                private=config.private,
                open_sites=config.open_sites,
                start_timeout=config.start_timeout,
            ),
            events,
        )
        app[BRIDGE] = bridge
        app[AUDIO] = AudioHub(bridge, config.recordings_dir)

    # aiohttp needs the bridge before the first request; create it synchronously
    # inside a temporary loop-independent helper via on_startup ordering.
    async def init_bridge(app_: web.Application) -> None:
        await make_bridge()

    app.on_startup.append(init_bridge)
    app.on_startup.append(_startup)
    app.on_cleanup.append(_cleanup)

    static_dir = config.static_dir
    app.router.add_get('/health', handle_health)
    app.router.add_get('/api/public', handle_public)
    app.router.add_post('/api/applications', handle_application_create)
    app.router.add_post('/api/auth/login', handle_login)
    app.router.add_post('/api/auth/register', handle_register)
    app.router.add_post('/api/auth/logout', handle_logout)
    app.router.add_get('/api/auth/me', handle_me)
    app.router.add_post('/api/auth/password', handle_password)
    app.router.add_get('/api/state', handle_state)
    app.router.add_get('/api/logs', handle_logs)
    app.router.add_get('/api/my/applications', handle_my_applications)
    app.router.add_get('/api/recordings', handle_recordings)
    app.router.add_get('/api/recordings/{name}', handle_recording_file)
    app.router.add_get('/api/recordings/{name}/download', handle_recording_download)
    app.router.add_delete('/api/recordings/{name}', handle_recording_delete)
    app.router.add_post('/api/bridge/{action}', handle_bridge_action)
    app.router.add_post('/api/legs/{index}/settings', handle_leg_settings)
    app.router.add_get('/api/legs/{index}/settings', handle_leg_settings)
    app.router.add_post('/api/legs/{index}/{action}', handle_leg_action)
    app.router.add_get('/api/proxy/stats', handle_proxy_stats)
    app.router.add_post('/api/proxy/{action}', handle_proxy_action)
    app.router.add_post('/api/recording/{action}', handle_recording_action)
    app.router.add_get('/api/admin/users', handle_admin_users)
    app.router.add_post('/api/admin/users', handle_admin_user_create)
    app.router.add_patch('/api/admin/users/{id}', handle_admin_user_update)
    app.router.add_delete('/api/admin/users/{id}', handle_admin_user_delete)
    app.router.add_post('/api/admin/users/{id}/password', handle_admin_user_password)
    app.router.add_get('/api/admin/invites', handle_admin_invites)
    app.router.add_post('/api/admin/invites', handle_admin_invites)
    app.router.add_delete('/api/admin/invites/{code}', handle_admin_invite_delete)
    app.router.add_get('/api/admin/applications', handle_admin_applications)
    app.router.add_post('/api/admin/applications/{id}/{action}', handle_admin_application_decide)
    app.router.add_get('/api/admin/audit', handle_admin_audit)
    app.router.add_get('/api/admin/settings', handle_admin_settings)
    app.router.add_put('/api/admin/settings', handle_admin_settings)
    app.router.add_get('/api/ws', handle_state_ws)
    app.router.add_get('/api/audio', handle_audio_ws)
    app.router.add_route('*', '/api/{tail:.*}', handle_api_not_found)

    if static_dir.is_dir():
        app.router.add_static('/static/', static_dir, name='static', append_version=True)
    app.router.add_get('/favicon.ico', handle_favicon)
    app.router.add_get('/{tail:.*}', handle_index)
    return app


def run(config: Config | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format='[%(levelname)s] %(message)s')
    config = config or Config.from_env(Path(__file__).resolve().parent.parent)
    app = create_app(config)
    web.run_app(app, host=config.host, port=config.port, print=lambda message: print(message, flush=True))
