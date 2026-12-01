import asyncio
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import socketserver
import ssl
import shutil
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_proxy as proxy
from browser_ipc import BrowserWorker


USER, PASSWORD = 'test-user', 'test:p@ss #$'
AUTH = b'Basic ' + base64.b64encode(f'{USER}:{PASSWORD}'.encode())


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def bridge(first, second):
    def copy(source, destination):
        try:
            while data := source.recv(65536):
                destination.sendall(data)
        except OSError:
            pass
        finally:
            try:
                destination.shutdown(socket.SHUT_WR)
            except OSError:
                pass
    thread = threading.Thread(target=copy, args=(first, second), daemon=True)
    thread.start()
    copy(second, first)


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.requests.append((self.path, self.headers.get('Proxy-Authorization')))
        if self.path == '/ws':
            self.send_response(101)
            self.send_header('Upgrade', 'websocket')
            self.send_header('Connection', 'Upgrade')
            self.end_headers()
            value = self.rfile.read(4)
            self.wfile.write(value)
            return
        body = b'<!doctype html><title>Proxy fixture</title><body>PROXY_OK</body>'
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class HTTPUpstream(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        lines = proxy.header(self.request).split(b'\r\n')
        if b'Proxy-Authorization: ' + AUTH not in lines:
            self.request.sendall(b'HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n')
            return
        method, target, version = lines[0].split(b' ', 2)
        self.server.seen.append((method, target))
        with socket.create_connection(self.server.origin) as origin:
            if method == b'CONNECT':
                self.request.sendall(b'HTTP/1.1 200 Connected\r\n\r\n')
            else:
                parsed = urlsplit(target.decode())
                path = (parsed.path or '/') + ('?' + parsed.query if parsed.query else '')
                fields = [line for line in lines[1:] if line and not line.lower().startswith(b'proxy-authorization:')]
                origin.sendall(method + b' ' + path.encode() + b' ' + version + b'\r\n' + b'\r\n'.join(fields) + b'\r\n\r\n')
            bridge(self.request, origin)


class SOCKSUpstream(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        assert proxy.exact(self.request, 3) == b'\x05\x01\x02'
        self.request.sendall(b'\x05\x02')
        assert proxy.exact(self.request, 1) == b'\x01'
        user = proxy.exact(self.request, proxy.exact(self.request, 1)[0])
        password = proxy.exact(self.request, proxy.exact(self.request, 1)[0])
        assert (user, password) == (USER.encode(), PASSWORD.encode())
        self.request.sendall(b'\x01\x00')
        assert proxy.exact(self.request, 4) == b'\x05\x01\x00\x03'
        host = proxy.exact(self.request, proxy.exact(self.request, 1)[0])
        port = int.from_bytes(proxy.exact(self.request, 2), 'big')
        self.server.seen.append((host, port))
        with socket.create_connection(self.server.origin) as origin:
            self.request.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50')
            bridge(self.request, origin)


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True


class Tests(unittest.TestCase):
    def test_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(proxy.ProxyConfig.from_env(), proxy.ProxyConfig('socks5', '127.0.0.1', 4000))
        with patch.dict(os.environ, {'NEKTO_PROXY_ENABLED': 'false'}, clear=True):
            self.assertIsNone(proxy.ProxyConfig.from_env())
        valid = dict(NEKTO_PROXY_ENABLED='true', NEKTO_PROXY_HOST='proxy.invalid', NEKTO_PROXY_PORT='1080',
                     NEKTO_PROXY_TYPE='socks5', NEKTO_PROXY_USERNAME=USER, NEKTO_PROXY_PASSWORD=PASSWORD)
        with patch.dict(os.environ, valid, clear=True):
            config = proxy.ProxyConfig.from_env()
            self.assertNotIn(PASSWORD, repr(config))
            self.assertEqual(config.password, PASSWORD)
        for key, value in [('NEKTO_PROXY_PORT', '0'), ('NEKTO_PROXY_HOST', 'http://host'),
                           ('NEKTO_PROXY_TYPE', 'invalid'), ('NEKTO_PROXY_ENABLED', 'yes')]:
            with self.subTest(key=key), patch.dict(os.environ, dict(valid, **{key:value}), clear=True):
                with self.assertRaises(RuntimeError) as error:
                    proxy.ProxyConfig.from_env()
                self.assertNotIn(PASSWORD, str(error.exception))

    def test_firefox_preserves_and_restores(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            (profile/'user.js').write_bytes(b'\xff unchanged while disabled')
            proxy.configure_firefox(profile, None)
            self.assertEqual((profile/'user.js').read_bytes(), b'\xff unchanged while disabled')
            original = b'// existing\r\nuser_pref("unrelated", "keep");\r\n'
            (profile/'user.js').write_bytes(original)
            (profile/'prefs.js').write_text('user_pref("network.proxy.type", 2);\nuser_pref("network.proxy.http", "old-proxy");')
            proxy.configure_firefox(profile, {'server':'http://127.0.0.1:12345'})
            content = (profile/'user.js').read_bytes()
            self.assertTrue(content.startswith(original))
            self.assertIn(b'12345', content)
            self.assertNotIn(PASSWORD.encode(), content)
            proxy.configure_firefox(profile, {'server':'http://127.0.0.1:23456'})
            self.assertEqual((profile/'user.js').read_text().count(proxy._START), 1)
            proxy.configure_firefox(profile, None)
            content = (profile/'user.js').read_bytes()
            self.assertTrue(content.startswith(original))
            self.assertIn(b'user_pref("network.proxy.type", 2);', content)
            self.assertIn(b'user_pref("network.proxy.http", "old-proxy");', content)

    def test_socks_firefox_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            proxy.configure_firefox(directory, {'server': 'socks5://127.0.0.1:4000'})
            content = (Path(directory) / 'user.js').read_text()
            self.assertIn('user_pref("network.proxy.socks", "127.0.0.1");', content)
            self.assertIn('user_pref("network.proxy.socks_port", 4000);', content)
            self.assertIn('user_pref("network.proxy.socks_remote_dns", true);', content)
            self.assertIn('user_pref("network.proxy.http", "");', content)
            proxy.configure_firefox(directory, None)
            self.assertIn('user_pref("network.proxy.socks_port", 0);', (Path(directory) / 'user.js').read_text())

    def test_old_firefox_saved_state_resets_new_socks_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / '.nekto-proxy-original.json').write_text('{"network.proxy.type": 0}')
            proxy.configure_firefox(directory, {'server': 'socks5://127.0.0.1:4000'})
            proxy.configure_firefox(directory, None)
            content = (Path(directory) / 'user.js').read_text()
            self.assertIn('user_pref("network.proxy.socks_port", 0);', content)
            self.assertIn('user_pref("network.proxy.socks_remote_dns", false);', content)

    def test_no_auth_socks_uses_exact_endpoint(self):
        class SocksGreeting(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(2)
                self.server.greetings.append(proxy.exact(self.request, 3))
                self.request.sendall(b'\x05\x00')

        with serving(Server(('127.0.0.1', 0), SocksGreeting)) as server:
            server.greetings = []
            config = proxy.ProxyConfig('socks5', '127.0.0.1', server.server_address[1])
            with patch.object(proxy.ProxyConfig, 'from_env', return_value=config), patch.object(proxy, 'ProxyRelay') as relay:
                self.assertEqual(proxy.browser_proxy(), {
                    'server': f'socks5://127.0.0.1:{config.port}', 'bypass': 'localhost,127.0.0.1,[::1]'})
                relay.assert_not_called()
            self.assertEqual(server.greetings, [b'\x05\x01\x00'])

    def test_proxy_recovers_after_temporary_disconnect(self):
        class RestartingSocks(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(2)
                self.server.greetings.append(proxy.exact(self.request, 3))
                if len(self.server.greetings) > 1:
                    self.request.sendall(b'\x05\x00')

        with serving(Server(('127.0.0.1', 0), RestartingSocks)) as server:
            server.greetings = []
            config = proxy.ProxyConfig('socks5', '127.0.0.1', server.server_address[1])
            with patch.object(proxy.ProxyConfig, 'from_env', return_value=config), patch.object(proxy.time, 'sleep') as sleep:
                self.assertEqual(proxy.browser_proxy()['server'], f'socks5://127.0.0.1:{config.port}')
            self.assertEqual(server.greetings, [b'\x05\x01\x00', b'\x05\x01\x00'])
            sleep.assert_called_once_with(1)

    def test_unavailable_socks_blocks_browser_launch(self):
        with socket.socket() as unavailable:
            unavailable.bind(('127.0.0.1', 0))
            config = proxy.ProxyConfig('socks5', '127.0.0.1', unavailable.getsockname()[1])
            worker = BrowserWorker()
            worker.call = AsyncMock()
            with patch.object(proxy.ProxyConfig, 'from_env', return_value=config), patch.object(proxy.time, 'sleep'):
                with self.assertRaisesRegex(RuntimeError, 'Запуск браузера остановлен'):
                    asyncio.run(worker.launch('blocked', profile='unused'))
            worker.call.assert_not_awaited()

    def test_rejected_socks_greeting_blocks_startup(self):
        connection = Mock()
        connection.recv.return_value = b'\x05\xff'
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        with patch.object(proxy.socket, 'create_connection', return_value=connection) as connect, \
                patch.object(proxy.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, 'отклонил подключение'):
                proxy.check_proxy(proxy.ProxyConfig('socks5', '127.0.0.1', 4000))
            connect.assert_called_once()
            sleep.assert_not_called()

    def test_socks_timeout_has_safe_error(self):
        with patch.object(proxy.socket, 'create_connection', side_effect=TimeoutError) as connect, \
                patch.object(proxy.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, 'socks5://127.0.0.1:4000') as error:
                proxy.check_proxy(proxy.ProxyConfig('socks5', '127.0.0.1', 4000, USER, PASSWORD))
            self.assertNotIn(PASSWORD, str(error.exception))
            self.assertEqual(connect.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
            self.assertTrue(all(call.args[0] == ('127.0.0.1', 4000) for call in connect.call_args_list))

    def test_manual_chrome_uses_separate_proxied_profile(self):
        import main
        options = {'server': 'socks5://127.0.0.1:4000'}
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), \
                patch.object(main, 'IS_LINUX', False), patch.object(main, 'protected_linux_browser', return_value=False), \
                patch.object(main, 'load_dotenv'), patch.object(main, 'browser_proxy', return_value=options), \
                patch.object(main, 'standard_browsers', return_value=[main.BrowserChoice('Chrome', 'chrome.exe')]), \
                patch.object(main.subprocess, 'Popen') as popen:
            main.open_manual_chrome()
            command = popen.call_args.args[0]
            self.assertIn('--proxy-server=socks5://127.0.0.1:4000', command)
            self.assertIn('--user-data-dir=' + str(Path(directory) / '.tools' / 'manual-chrome-profile'), command)
            self.assertIn('--force-webrtc-ip-handling-policy=disable_non_proxied_udp', command)

    def test_ipc_passes_proxy_in_regular_and_private_modes(self):
        async def check():
            worker = BrowserWorker()
            worker.call = AsyncMock(return_value={})
            options = {'server': 'socks5://127.0.0.1:4000', 'bypass': 'localhost,127.0.0.1,[::1]'}
            with patch('browser_ipc.browser_proxy', return_value=options):
                for private in (False, True):
                    await worker.launch('fixture', profile='unused', private=private)
                    arguments = worker.call.call_args.args[1]
                    self.assertEqual(arguments['proxy'], options)
                    self.assertEqual(arguments['private'], private)
        asyncio.run(check())

    def test_native_browser_commands(self):
        import main
        options = {'server':'http://127.0.0.1:12345'}
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), patch('main.browser_proxy', return_value=options):
            manager = SimpleNamespace(private=True, separate_profiles=True, page_audio=False, profiles={}, cleaned_profiles=set())
            chrome = main.BrowserChoice('Chrome', str(Path(directory)/'installed-chrome-1'/'chrome.exe'))
            command = main.BridgeManager.browser_command(manager, chrome, 'https://nekto.me/audiochat')
            self.assertIn('--proxy-server=http://127.0.0.1:12345', command)
            self.assertIn('--disable-quic', command)
            firefox = main.BrowserChoice('Firefox', str(Path(directory)/'private-firefox-1'/'firefox.exe'))
            command = main.BridgeManager.browser_command(manager, firefox, 'https://nekto.me/audiochat')
            self.assertIn('-profile', command)
            self.assertIn('-no-remote', command)
            prefs = (manager.profiles[firefox.path]/'user.js').read_text()
            self.assertIn('12345', prefs)
            self.assertNotIn(PASSWORD, prefs)
            with patch('main.browser_proxy', return_value=None):
                main.BridgeManager.browser_command(manager, firefox, 'about:blank')
            self.assertIn('user_pref("network.proxy.type", 0);', (manager.profiles[firefox.path]/'user.js').read_text())

    def test_no_direct_fallback(self):
        with socket.socket() as unavailable:
            unavailable.bind(('127.0.0.1', 0))
            relay = proxy.ProxyRelay(proxy.ProxyConfig('http', '127.0.0.1', unavailable.getsockname()[1]))
            try:
                with socket.create_connection(relay.server_address, timeout=5) as client:
                    client.sendall(b'CONNECT reachable.invalid:443 HTTP/1.1\r\n\r\n')
                    self.assertIn(b'502', proxy.header(client))
            finally:
                relay.close()

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 is needed to generate a temporary TLS certificate')
    def test_https_proxy_and_https_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            script = '''
            $rsa = [System.Security.Cryptography.RSA]::Create(2048)
            $req = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
                'CN=localhost', $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
                [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
            $san = [System.Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
            $san.AddDnsName('localhost')
            $req.CertificateExtensions.Add($san.Build())
            $cert = $req.CreateSelfSigned([DateTimeOffset]::UtcNow.AddDays(-1), [DateTimeOffset]::UtcNow.AddDays(1))
            [System.IO.File]::WriteAllText((Join-Path $env:NEKTO_TEST_CERT_DIRECTORY 'cert.pem'), $cert.ExportCertificatePem())
            [System.IO.File]::WriteAllText((Join-Path $env:NEKTO_TEST_CERT_DIRECTORY 'key.pem'), $rsa.ExportPkcs8PrivateKeyPem())
            $cert.Dispose()
            $rsa.Dispose()
            '''
            subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', script],
                           env=dict(os.environ, NEKTO_TEST_CERT_DIRECTORY=directory), check=True, capture_output=True, timeout=20)
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(str(Path(directory)/'cert.pem'), str(Path(directory)/'key.pem'))
            trusted = ssl.create_default_context(cafile=str(Path(directory)/'cert.pem'))
            origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
            origin.requests = []
            origin.socket = server_context.wrap_socket(origin.socket, server_side=True)
            with serving(origin), serving(Server(('127.0.0.1', 0), HTTPUpstream)) as upstream:
                upstream.origin, upstream.seen = origin.server_address, []
                upstream.socket = server_context.wrap_socket(upstream.socket, server_side=True)
                relay = proxy.ProxyRelay(proxy.ProxyConfig('https', 'localhost', upstream.server_address[1], USER, PASSWORD))
                try:
                    with patch('browser_proxy.ssl.create_default_context', return_value=trusted):
                        with socket.create_connection(relay.server_address, timeout=10) as client:
                            client.sendall(b'CONNECT localhost:443 HTTP/1.1\r\nHost: localhost\r\n\r\n')
                            self.assertIn(b'200', proxy.header(client))
                            with trusted.wrap_socket(client, server_hostname='localhost') as tls:
                                tls.sendall(b'GET /secure HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
                                response = bytearray()
                                while chunk := tls.recv(65536):
                                    response.extend(chunk)
                                self.assertIn(b'PROXY_OK', response)
                    self.assertTrue(upstream.seen)
                    self.assertTrue(all(auth is None for _, auth in origin.requests))
                finally:
                    relay.close()

    def test_http_socks_auth_tunnel_upgrade_and_browsers(self):
        origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
        origin.requests = []
        with serving(origin):
            for scheme, handler in [('http', HTTPUpstream), ('socks5', SOCKSUpstream)]:
                with self.subTest(scheme=scheme), serving(Server(('127.0.0.1', 0), handler)) as upstream:
                    upstream.origin, upstream.seen = origin.server_address, []
                    relay = proxy.ProxyRelay(proxy.ProxyConfig(scheme, '127.0.0.1', upstream.server_address[1], USER, PASSWORD))
                    try:
                        for tunneled in (False, True):
                            with socket.create_connection(relay.server_address, timeout=10) as client:
                                if tunneled:
                                    client.sendall(b'CONNECT fixture.invalid:443 HTTP/1.1\r\nHost: fixture.invalid\r\n\r\n')
                                    self.assertIn(b'200', proxy.header(client))
                                target = '/page?one=two' if tunneled else 'http://fixture.invalid/page?one=two'
                                client.sendall(f'GET {target} HTTP/1.1\r\nHost: fixture.invalid\r\nConnection: close\r\n\r\n'.encode())
                                response = bytearray()
                                while chunk := client.recv(65536):
                                    response.extend(chunk)
                                self.assertIn(b'PROXY_OK', response)
                        with socket.create_connection(relay.server_address, timeout=10) as client:
                            client.sendall(b'GET http://fixture.invalid/ws HTTP/1.1\r\nHost: fixture.invalid\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n')
                            self.assertIn(b'101', proxy.header(client))
                            client.sendall(b'PING')
                            self.assertEqual(proxy.exact(client, 4), b'PING')
                        asyncio.run(self.browsers(relay, origin.server_address[1]))
                        self.assertTrue(upstream.seen)
                    finally:
                        relay.close()
            self.assertTrue(all(auth is None for _, auth in origin.requests))

    async def browsers(self, relay, origin_port):
        from playwright.async_api import async_playwright
        options = {'server':relay.url, 'bypass':'localhost,127.0.0.1,[::1]'}
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel='chrome', headless=True, proxy=options)
            try:
                context = await browser.new_context(proxy=options)
                for _ in range(2):
                    page = await context.new_page()
                    await page.goto('http://fixture.invalid/browser', timeout=15000)
                    self.assertEqual(await page.title(), 'Proxy fixture')
                local = await context.new_page()
                await local.goto(f'http://127.0.0.1:{origin_port}/local', timeout=10000)
                self.assertEqual(await local.title(), 'Proxy fixture')
            finally:
                await browser.close()
        with tempfile.TemporaryDirectory() as directory, patch('browser_ipc.browser_proxy', return_value=options):
            worker = BrowserWorker()
            await worker.start()
            try:
                for private in (False, True):
                    name = 'private' if private else 'persistent'
                    await worker.launch(name, profile=directory, private=private, headless=True)
                    await worker.call('goto', dict(session=name, url='http://fixture.invalid/worker'), timeout=30)
                    await worker.call('close', dict(session=name))
            finally:
                await worker.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
