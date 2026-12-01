"""Access requests, site settings and the audit trail."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from .auth import AuthError, clean_text
from .store import JsonStore

DEFAULT_SETTINGS: dict[str, Any] = {
    'site_name': 'NektoBridge',
    'tagline': 'Голосовой мост Nekto.me прямо в браузере',
    'description': (
        'Слушайте собеседников Nekto.me, говорите с ними и управляйте поиском '
        'из одного веб-интерфейса. Без Discord, установки ботов и лишних аккаунтов.'
    ),
    'support_contact': '',
    'access_note': 'Доступ выдаётся после рассмотрения заявки администратором.',
    'announcement': '',
    'open_registration': False,
    'registration_note': 'Регистрация по приглашению. Оставьте заявку, чтобы получить доступ.',
    'features': {
        'recording': True,
        'applications': True,
        'microphone': True,
        'multi_leg': True,
    },
    'links': {
        'telegram': '',
        'email': '',
    },
    'updated_at': None,
}


def default_settings() -> dict:
    return json.loads(json.dumps(DEFAULT_SETTINGS))


PUBLIC_KEYS = (
    'site_name', 'tagline', 'description', 'support_contact', 'access_note',
    'announcement', 'registration_note', 'features', 'links',
)


class SettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.store = JsonStore(self.path, {'version': 1, 'settings': default_settings()})

    async def load(self) -> None:
        await self.store.load()

    async def get(self) -> dict:
        data = await self.store.read()
        settings = default_settings()
        settings.update(data.get('settings') or {})
        return settings

    async def update(self, changes: dict) -> dict:
        def mutate(data: dict) -> dict:
            data.setdefault('version', 1)
            settings = data.setdefault('settings', default_settings())
            for key, value in changes.items():
                if key in DEFAULT_SETTINGS and key not in ('updated_at',):
                    settings[key] = value
            settings['updated_at'] = time.time()
            return settings

        return await self.store.update(mutate)

    async def public(self) -> dict:
        settings = await self.get()
        return {key: settings.get(key) for key in PUBLIC_KEYS}


class ApplicationStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.store = JsonStore(self.path, {'version': 1, 'counter': 0, 'applications': {}})

    async def load(self) -> None:
        await self.store.load()

    async def create(self, *, name: str, contact: str, message: str, user_id: str | None = None, ip: str = '') -> dict:
        name = clean_text(name, minimum=2, maximum=80)
        contact = clean_text(contact, minimum=3, maximum=120)
        message = clean_text(message, maximum=1500)
        application = {
            'id': uuid.uuid4().hex[:12],
            'number': 0,
            'name': name,
            'contact': contact,
            'message': message,
            'user_id': user_id,
            'ip': ip,
            'status': 'pending',
            'created_at': time.time(),
            'decided_at': None,
            'decided_by': None,
            'reason': '',
            'invite': None,
        }

        def mutate(data: dict) -> dict:
            data.setdefault('version', 1)
            data.setdefault('applications', {})
            data['counter'] = int(data.get('counter') or 0) + 1
            application['number'] = data['counter']
            data['applications'][application['id']] = application
            return application

        return await self.store.update(mutate)

    async def list(self, *, status: str | None = None, user_id: str | None = None) -> list[dict]:
        data = await self.store.read()
        items = list((data.get('applications') or {}).values())
        if status:
            items = [item for item in items if item.get('status') == status]
        if user_id:
            items = [item for item in items if item.get('user_id') == user_id]
        return sorted(items, key=lambda item: item.get('created_at') or 0, reverse=True)

    async def get(self, application_id: str) -> dict | None:
        data = await self.store.read()
        return (data.get('applications') or {}).get(application_id)

    async def decide(
        self,
        application_id: str,
        *,
        status: str,
        decided_by: str,
        reason: str = '',
        invite: dict | None = None,
    ) -> dict:
        if status not in ('approved', 'rejected', 'pending'):
            raise AuthError('Неизвестный статус заявки.')

        def mutate(data: dict) -> dict:
            application = (data.get('applications') or {}).get(application_id)
            if application is None:
                raise AuthError('Заявка не найдена.')
            application['status'] = status
            application['decided_at'] = time.time()
            application['decided_by'] = decided_by
            application['reason'] = clean_text(reason, maximum=500)
            if invite:
                application['invite'] = {'code': invite['code'], 'role': invite['role']}
            return application

        return await self.store.update(mutate)

    async def stats(self) -> dict:
        data = await self.store.read()
        items = list((data.get('applications') or {}).values())
        counts = {'pending': 0, 'approved': 0, 'rejected': 0}
        for item in items:
            status = item.get('status')
            if status in counts:
                counts[status] += 1
        return {'total': len(items), **counts}


class AuditLog:
    def __init__(self, path: Path, maxlen: int = 400):
        self.path = Path(path)
        self.entries: deque[dict] = deque(maxlen=maxlen)
        self.lock = threading.Lock()

    def add(self, *, actor: str, action: str, target: str = '', detail: str = '', ip: str = '') -> dict:
        entry = {
            'ts': time.time(),
            'actor': actor,
            'action': action,
            'target': target,
            'detail': detail,
            'ip': ip,
        }
        with self.lock:
            self.entries.append(entry)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, 'a', encoding='utf-8') as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
            except OSError:
                pass
        return entry

    def recent(self, limit: int = 200) -> list[dict]:
        with self.lock:
            return list(self.entries)[-limit:]
