"""Integration tests for the no-Discord web panel.

Run with the project virtualenv:

    .venv-linux/bin/python -m unittest tests.test_webapp -v

pytest is not required.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp.server import Config, create_app  # noqa: E402


class WebAppTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix='nekto-web-test-')
        root = Path(self.tmp.name)
        self.config = Config(
            root=ROOT,
            data_dir=root / 'data',
            static_dir=ROOT / 'webapp' / 'static',
            recordings_dir=root / 'recordings',
            mode='demo',
            browser_count=2,
            admin_login='admin',
            admin_password='test-password-123',
        )
        self.app = create_app(self.config)
        self.server = TestServer(self.app, host='127.0.0.1')
        await self.server.start_server()
        self.base = str(self.server.make_url('/')).rstrip('/')
        self.jar = aiohttp.CookieJar(unsafe=True)
        self.http = aiohttp.ClientSession(base_url=self.base, cookie_jar=self.jar)
        self.csrf = ''

    async def asyncTearDown(self) -> None:
        await self.http.close()
        await self.server.close()
        self.tmp.cleanup()

    async def login(self, login: str = 'admin', password: str = 'test-password-123') -> dict:
        response = await self.http.post('/api/auth/login', json={'login': login, 'password': password})
        self.assertEqual(response.status, 200, await response.text())
        data = await response.json()
        self.csrf = data['csrf']
        return data

    def headers(self, csrf: str | None = None) -> dict:
        return {'X-CSRF-Token': csrf if csrf is not None else self.csrf}

    # ------------------------------------------------------------------
    # Public endpoints and authentication
    # ------------------------------------------------------------------

    async def test_public_health_and_protected_state(self) -> None:
        response = await self.http.get('/health')
        self.assertEqual(response.status, 200)
        health = await response.json()
        self.assertTrue(health['ok'])
        self.assertEqual(health['mode'], 'demo')

        response = await self.http.get('/api/public')
        self.assertEqual(response.status, 200)
        public = await response.json()
        self.assertIn('site_name', public['site'])
        self.assertFalse(public['open_registration'])

        response = await self.http.get('/api/state')
        self.assertEqual(response.status, 401)
        self.assertEqual((await response.json())['error'], 'Требуется вход.')

        response = await self.http.get('/')
        self.assertEqual(response.status, 200)
        self.assertIn('NektoBridge', await response.text())

    async def test_login_logout_and_csrf(self) -> None:
        response = await self.http.post('/api/auth/login', json={'login': 'admin', 'password': 'wrong'})
        self.assertEqual(response.status, 401)

        data = await self.login()
        self.assertEqual(data['user']['role'], 'admin')
        self.assertTrue(data['csrf'])

        state = await (await self.http.get('/api/state')).json()
        self.assertEqual(state['user']['login'], 'admin')
        self.assertTrue(state['permissions']['admin'])
        self.assertTrue(state['permissions']['control'])
        self.assertEqual(state['csrf'], self.csrf)

        # Unsafe requests need the CSRF header.
        response = await self.http.post('/api/bridge/start')
        self.assertEqual(response.status, 403)

        response = await self.http.post('/api/bridge/start', headers=self.headers('nope'))
        self.assertEqual(response.status, 403)

        response = await self.http.post('/api/bridge/start', headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())['state']['running'])

        response = await self.http.post('/api/auth/logout', headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertEqual((await self.http.get('/api/state')).status, 401)

    async def test_foreign_origin_rejected(self) -> None:
        await self.login()
        response = await self.http.post(
            '/api/bridge/start',
            headers={**self.headers(), 'Origin': 'https://evil.example'},
        )
        self.assertEqual(response.status, 403)

    # ------------------------------------------------------------------
    # Bridge, legs, settings, recording
    # ------------------------------------------------------------------

    async def test_bridge_legs_and_filters(self) -> None:
        await self.login()
        response = await self.http.post('/api/bridge/start', headers=self.headers())
        state = (await response.json())['state']
        self.assertTrue(state['running'])
        self.assertEqual(len(state['legs']), 2)

        response = await self.http.get('/api/legs/0/settings')
        self.assertEqual(response.status, 200)
        groups = (await response.json())['groups']
        self.assertIn('my_gender', groups)

        values = {'my_gender': ['Девушка'], 'peer_gender': ['Парень']}
        response = await self.http.post('/api/legs/0/settings', json={'values': values}, headers=self.headers())
        self.assertEqual(response.status, 200)
        state = await (await self.http.get('/api/state')).json()
        self.assertEqual(state['legs'][0]['settings']['my_gender'], ['Девушка'])

        response = await self.http.post('/api/legs/0/search', headers=self.headers())
        self.assertEqual(response.status, 200)
        await asyncio.sleep(1.8)
        state = await (await self.http.get('/api/state')).json()
        self.assertEqual(state['legs'][0]['state'], 'В разговоре')
        self.assertIsNotNone(state['legs'][0]['peer'])

        response = await self.http.post('/api/legs/0/disconnect', headers=self.headers())
        self.assertEqual(response.status, 200)

        response = await self.http.post('/api/legs/0/enable', json={'enabled': False}, headers=self.headers())
        self.assertEqual(response.status, 200)
        state = await (await self.http.get('/api/state')).json()
        self.assertFalse(state['legs'][0]['enabled'])

        response = await self.http.post('/api/legs/99/search', headers=self.headers())
        self.assertEqual(response.status, 404)

        response = await self.http.post('/api/bridge/stop', headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertFalse((await response.json())['state']['running'])

    async def test_recording_lifecycle(self) -> None:
        await self.login()
        await self.http.post('/api/bridge/start', headers=self.headers())

        response = await self.http.post('/api/recording/start', json={'label': 'test'}, headers=self.headers())
        self.assertEqual(response.status, 200)
        name = (await response.json())['recording']['name']
        self.assertTrue(name.startswith('test_'))
        self.assertTrue(name.endswith('.wav'))

        await asyncio.sleep(1.1)
        response = await self.http.post('/api/recording/stop', headers=self.headers())
        self.assertEqual(response.status, 200)
        info = (await response.json())['recording']
        self.assertGreater(info['bytes'], 44)
        self.assertGreaterEqual(info['duration'], 0.5)

        recordings = (await (await self.http.get('/api/recordings')).json())['recordings']
        self.assertEqual([item['name'] for item in recordings], [name])

        response = await self.http.get(f'/api/recordings/{name}')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Content-Type'], 'audio/wav')
        body = await response.read()
        self.assertTrue(body.startswith(b'RIFF'))

        response = await self.http.get(f'/api/recordings/{name}', headers={'Range': 'bytes=0-15'})
        self.assertEqual(response.status, 206)
        self.assertEqual(len(await response.read()), 16)

        response = await self.http.get('/api/recordings/../secret.wav')
        self.assertIn(response.status, (404, 405))

        response = await self.http.delete(f'/api/recordings/{name}', headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertEqual((await (await self.http.get('/api/recordings')).json())['recordings'], [])

    async def test_recordings_are_separated_from_legacy_opus(self) -> None:
        # The web panel only lists WAV files and defaults to its own folder,
        # so legacy Discord .opus recordings are not exposed by accident.
        self.assertNotEqual(self.config.recordings_dir.resolve(), (ROOT / 'recordings').resolve())
        self.assertEqual(self.config.recordings_dir.name, 'recordings')

    # ------------------------------------------------------------------
    # Access flow: application -> invite -> registration
    # ------------------------------------------------------------------

    async def test_application_invite_registration_and_roles(self) -> None:
        response = await self.http.post('/api/applications', json={
            'name': 'Тестовый гость',
            'contact': '@guest',
            'message': 'Хочу доступ',
        })
        self.assertEqual(response.status, 201)
        application = await response.json()
        self.assertEqual(application['number'], 1)

        await self.login()
        applications = await (await self.http.get('/api/admin/applications')).json()
        self.assertEqual(applications['stats']['pending'], 1)

        response = await self.http.post(
            f"/api/admin/applications/{application['id']}/approve",
            json={'role': 'operator', 'days': 7},
            headers=self.headers(),
        )
        self.assertEqual(response.status, 200)
        approved = await response.json()
        invite_code = approved['invite']['code']
        self.assertEqual(approved['application']['status'], 'approved')

        await self.http.post('/api/auth/logout', headers=self.headers())

        response = await self.http.post('/api/auth/register', json={
            'login': 'operator1',
            'password': 'operator-password',
            'name': 'Оператор',
            'invite': invite_code,
        })
        self.assertEqual(response.status, 201, await response.text())
        registered = await response.json()
        self.assertEqual(registered['user']['role'], 'operator')
        self.csrf = registered['csrf']

        state = await (await self.http.get('/api/state')).json()
        self.assertTrue(state['permissions']['control'])
        self.assertFalse(state['permissions']['admin'])

        response = await self.http.get('/api/admin/users')
        self.assertEqual(response.status, 403)

        response = await self.http.post('/api/bridge/start', headers=self.headers())
        self.assertEqual(response.status, 200)

        response = await self.http.get('/api/my/applications')
        self.assertEqual(response.status, 200)

        # The same invite cannot be used twice.
        await self.http.post('/api/auth/logout', headers=self.headers())
        response = await self.http.post('/api/auth/register', json={
            'login': 'operator2',
            'password': 'operator-password',
            'invite': invite_code,
        })
        self.assertEqual(response.status, 400)

    async def test_registration_requires_invite_by_default(self) -> None:
        response = await self.http.post('/api/auth/register', json={
            'login': 'randomuser',
            'password': 'long-password-1',
        })
        self.assertEqual(response.status, 403)

    # ------------------------------------------------------------------
    # Administration
    # ------------------------------------------------------------------

    async def test_admin_users_invites_settings_and_audit(self) -> None:
        await self.login()

        response = await self.http.post('/api/admin/users', json={
            'login': 'viewer1',
            'name': 'Наблюдатель',
            'role': 'viewer',
            'password': 'viewer-password-1',
        }, headers=self.headers())
        self.assertEqual(response.status, 201)
        user = (await response.json())['user']

        response = await self.http.patch(
            f"/api/admin/users/{user['id']}",
            json={'role': 'operator'},
            headers=self.headers(),
        )
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())['user']['role'], 'operator')

        response = await self.http.post(f"/api/admin/users/{user['id']}/password", headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())['password'])

        response = await self.http.post('/api/admin/invites', json={
            'role': 'viewer', 'days': 3, 'note': 'test',
        }, headers=self.headers())
        self.assertEqual(response.status, 201)
        invite = (await response.json())['invite']

        response = await self.http.delete(f"/api/admin/invites/{invite['code']}", headers=self.headers())
        self.assertEqual(response.status, 200)

        response = await self.http.put('/api/admin/settings', json={
            'site_name': 'Тестовый мост',
            'tagline': 'Заголовок',
            'open_registration': False,
            'features': {'recording': True, 'applications': True, 'microphone': False, 'multi_leg': True},
            'links': {'telegram': '@test'},
        }, headers=self.headers())
        self.assertEqual(response.status, 200)
        settings = (await response.json())['settings']
        self.assertEqual(settings['site_name'], 'Тестовый мост')
        self.assertFalse(settings['features']['microphone'])

        public = await (await self.http.get('/api/public')).json()
        self.assertEqual(public['site']['site_name'], 'Тестовый мост')

        audit = await (await self.http.get('/api/admin/audit')).json()
        actions = {entry['action'] for entry in audit['entries']}
        self.assertIn('user.create', actions)
        self.assertIn('settings.update', actions)

        response = await self.http.delete(f"/api/admin/users/{user['id']}", headers=self.headers())
        self.assertEqual(response.status, 200)

        # The last admin cannot be deleted.
        me = (await (await self.http.get('/api/auth/me')).json())['user']
        response = await self.http.delete(f"/api/admin/users/{me['id']}", headers=self.headers())
        self.assertEqual(response.status, 400)

    async def test_disabled_features_are_enforced(self) -> None:
        await self.login()
        response = await self.http.put('/api/admin/settings', json={
            'features': {
                'recording': False,
                'applications': False,
                'microphone': False,
                'multi_leg': True,
            },
        }, headers=self.headers())
        self.assertEqual(response.status, 200)

        response = await self.http.post('/api/recording/start', headers=self.headers())
        self.assertEqual(response.status, 403)

        response = await self.http.post('/api/bridge/microphone', json={'enabled': True}, headers=self.headers())
        self.assertEqual(response.status, 403)

        response = await self.http.post('/api/applications', json={
            'name': 'Гость',
            'contact': '@guest',
        })
        self.assertEqual(response.status, 403)

    # ------------------------------------------------------------------
    # WebSockets
    # ------------------------------------------------------------------

    async def test_state_and_audio_websockets(self) -> None:
        await self.login()
        await self.http.post('/api/bridge/start', headers=self.headers())

        async with self.http.ws_connect('/api/ws') as ws:
            seen = set()
            for _ in range(6):
                message = await asyncio.wait_for(ws.receive(), timeout=4)
                self.assertEqual(message.type, aiohttp.WSMsgType.TEXT)
                payload = json.loads(message.data)
                seen.add(payload['type'])
                if 'state' in seen and 'logs' in seen:
                    break
            self.assertIn('state', seen)
            self.assertIn('logs', seen)

            await ws.send_json({'type': 'ping'})
            for _ in range(6):
                message = await asyncio.wait_for(ws.receive(), timeout=4)
                payload = json.loads(message.data)
                if payload['type'] == 'pong':
                    break
            else:
                self.fail('No pong received')

        async with self.http.ws_connect('/api/audio') as ws:
            await ws.send_bytes(b'\x00\x01' * 960)
            await ws.send_json({'type': 'monitor', 'enabled': False})
            await ws.send_json({'type': 'ping'})
            for _ in range(4):
                message = await asyncio.wait_for(ws.receive(), timeout=4)
                if message.type == aiohttp.WSMsgType.TEXT:
                    if json.loads(message.data).get('type') == 'pong':
                        break
                elif message.type == aiohttp.WSMsgType.BINARY:
                    self.assertIsInstance(message.data, bytes)

    async def test_websocket_requires_login(self) -> None:
        response = await self.http.get('/api/ws')
        self.assertEqual(response.status, 401)

    async def test_reverse_proxy_headers(self) -> None:
        proxy_tmp = tempfile.TemporaryDirectory(prefix='nekto-web-proxy-')
        config = Config(
            root=ROOT,
            data_dir=Path(proxy_tmp.name) / 'data',
            static_dir=ROOT / 'webapp' / 'static',
            recordings_dir=Path(proxy_tmp.name) / 'recordings',
            mode='demo',
            browser_count=1,
            admin_login='admin',
            admin_password='proxy-password-123',
            trust_proxy=True,
            public_origin='https://bridge.example.com',
        )
        app = create_app(config)
        server = TestServer(app, host='127.0.0.1')
        await server.start_server()
        session = aiohttp.ClientSession(base_url=str(server.make_url('/')).rstrip('/'), cookie_jar=aiohttp.CookieJar(unsafe=True))
        try:
            response = await session.post(
                '/api/auth/login',
                json={'login': 'admin', 'password': 'proxy-password-123'},
                headers={'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'bridge.example.com'},
            )
            self.assertEqual(response.status, 200)
            cookie = response.headers.get('Set-Cookie', '')
            self.assertIn('Secure', cookie)
            self.assertIn('SameSite=Lax', cookie)
            csrf = (await response.json())['csrf']
            # TestServer speaks plain HTTP, so a Secure cookie is not replayed
            # automatically. Send it explicitly to emulate an HTTPS proxy.
            token = cookie.split(';', 1)[0]
            auth = {'Cookie': token, 'X-CSRF-Token': csrf, 'X-Forwarded-Host': 'bridge.example.com'}

            response = await session.post(
                '/api/bridge/start',
                headers={**auth, 'Origin': 'https://bridge.example.com'},
            )
            self.assertEqual(response.status, 200, await response.text())

            response = await session.post(
                '/api/bridge/stop',
                headers={**auth, 'Origin': 'https://evil.example'},
            )
            self.assertEqual(response.status, 403)

            response = await session.post(
                '/api/bridge/stop',
                headers={**auth, 'Origin': 'https://bridge.example.com'},
            )
            self.assertEqual(response.status, 200, await response.text())
        finally:
            await session.close()
            await server.close()
            proxy_tmp.cleanup()


if __name__ == '__main__':
    unittest.main()
