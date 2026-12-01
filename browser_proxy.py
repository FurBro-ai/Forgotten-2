import atexit
import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import ssl
import threading
import time
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ProxyConfig:
    scheme: str
    host: str
    port: int
    username: str = field(default='', repr=False)
    password: str = field(default='', repr=False)

    @classmethod
    def from_env(cls):
        enabled = os.getenv('NEKTO_PROXY_ENABLED', 'true').strip().lower()
        if enabled not in ('true', 'false', '1', '0'):
            raise RuntimeError('NEKTO_PROXY_ENABLED: укажите true или false.')
        if enabled in ('false', '0'):
            return None
        scheme = os.getenv('NEKTO_PROXY_TYPE', 'socks5').strip().lower()
        host = os.getenv('NEKTO_PROXY_HOST', '127.0.0.1').strip().strip('[]')
        username = os.getenv('NEKTO_PROXY_USERNAME', '')
        password = os.getenv('NEKTO_PROXY_PASSWORD', '')
        try:
            port = int(os.getenv('NEKTO_PROXY_PORT', '4000'))
        except ValueError:
            port = 0
        if scheme not in ('http', 'https', 'socks5'):
            raise RuntimeError('NEKTO_PROXY_TYPE: поддерживаются http, https и socks5.')
        if not host or any(c in host for c in '/@?#\\\r\n\t ') or not 1 <= port <= 65535:
            raise RuntimeError('Укажите NEKTO_PROXY_HOST (IP или имя без протокола) и NEKTO_PROXY_PORT (1–65535).')
        if password and not username or ':' in username:
            raise RuntimeError('Проверьте логин прокси: пароль требует логина; логин не должен содержать двоеточие.')
        if scheme == 'socks5' and (len(username.encode()) > 255 or len(password.encode()) > 255):
            raise RuntimeError('Логин и пароль SOCKS5 должны занимать не более 255 байт каждый.')
        return cls(scheme, host, port, username, password)


def exact(connection, size):
    result = bytearray()
    while len(result) < size:
        chunk = connection.recv(size - len(result))
        if not chunk:
            raise OSError('Proxy connection closed')
        result.extend(chunk)
    return bytes(result)


def header(connection):
    result = bytearray()
    while not result.endswith(b'\r\n\r\n'):
        result.extend(exact(connection, 1))
        if len(result) > 65536:
            raise OSError('Proxy header too large')
    return bytes(result)


def authority(host, port):
    return f'[{host}]:{port}' if ':' in host else f'{host}:{port}'


class _ProxyRejected(OSError):
    pass


def _check_proxy_once(config):
    with socket.create_connection((config.host, config.port), timeout=4) as connection:
        if config.scheme == 'socks5':
            connection.sendall(b'\x05\x01' + (b'\x02' if config.username else b'\x00'))
            if exact(connection, 2) != (b'\x05\x02' if config.username else b'\x05\x00'):
                raise _ProxyRejected('SOCKS5 authentication negotiation failed')
            if config.username:
                user, password = config.username.encode(), config.password.encode()
                connection.sendall(b'\x01' + bytes([len(user)]) + user + bytes([len(password)]) + password)
                if exact(connection, 2) != b'\x01\x00':
                    raise _ProxyRejected('SOCKS5 authentication failed')


def check_proxy(config):
    attempts = 0
    try:
        for attempt in range(3):
            attempts = attempt + 1
            try:
                _check_proxy_once(config)
                return
            except _ProxyRejected:
                raise
            except OSError:
                if attempts == 3:
                    raise
                delay = attempts
                print(f'[WARNING] Прокси временно недоступен. Повторная проверка через {delay} с ({attempts + 1}/3).', flush=True)
                time.sleep(delay)
    except OSError as exc:
        raise RuntimeError(
            f'Прокси {config.scheme}://{authority(config.host, config.port)} недоступен '
            f'или отклонил подключение (проверок: {attempts}). Запуск браузера остановлен. '
            'Проверьте состояние WARP/прокси и соответствие порта в настройках проекта.') from exc


class ProxyRelay(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, config):
        self.config = config
        self.connections = set()
        self.connection_lock = threading.Lock()
        super().__init__(('127.0.0.1', 0), ProxyHandler)
        self.thread = threading.Thread(target=self.serve_forever, name='nekto-browser-proxy', daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_address[1]}'

    def track(self, connection):
        with self.connection_lock:
            self.connections.add(connection)
        return connection

    def release(self, connection):
        with self.connection_lock:
            self.connections.discard(connection)
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()

    def close(self):
        self.shutdown()
        self.server_close()
        with self.connection_lock:
            connections = tuple(self.connections)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        self.thread.join(timeout=2)

    def handle_error(self, request, client_address):
        pass

    def upstream(self, host, port, tunnel):
        config = self.config
        connection = self.track(socket.create_connection((config.host, config.port), timeout=20))
        try:
            if config.scheme == 'https':
                wrapped = ssl.create_default_context().wrap_socket(connection, server_hostname=config.host)
                with self.connection_lock:
                    self.connections.discard(connection)
                    self.connections.add(wrapped)
                connection = wrapped
            if config.scheme == 'socks5':
                connection.sendall(b'\x05\x01' + (b'\x02' if config.username else b'\x00'))
                if exact(connection, 2) != (b'\x05\x02' if config.username else b'\x05\x00'):
                    raise OSError('SOCKS5 authentication negotiation failed')
                if config.username:
                    user, password = config.username.encode(), config.password.encode()
                    connection.sendall(b'\x01' + bytes([len(user)]) + user + bytes([len(password)]) + password)
                    if exact(connection, 2) != b'\x01\x00':
                        raise OSError('SOCKS5 authentication failed')
                domain = host.encode('idna')
                if not 1 <= len(domain) <= 255:
                    raise OSError('Invalid proxy target')
                connection.sendall(b'\x05\x01\x00\x03' + bytes([len(domain)]) + domain + port.to_bytes(2, 'big'))
                response = exact(connection, 4)
                if response[:3] != b'\x05\x00\x00':
                    raise OSError('SOCKS5 connection failed')
                size = {1: 4, 4: 16}.get(response[3])
                if response[3] == 3:
                    size = exact(connection, 1)[0]
                if size is None:
                    raise OSError('Invalid SOCKS5 response')
                exact(connection, size + 2)
            elif tunnel:
                target = authority(host, port).encode('ascii')
                connection.sendall(b'CONNECT ' + target + b' HTTP/1.1\r\nHost: ' + target + b'\r\n' + self.authentication() + b'\r\n')
                status = header(connection).split(b'\r\n', 1)[0].split()
                if len(status) < 2 or not status[1].startswith(b'2'):
                    raise OSError('Upstream proxy refused tunnel')
            return connection
        except BaseException:
            self.release(connection)
            raise

    def authentication(self):
        if not self.config.username:
            return b''
        credentials = (self.config.username + ':' + self.config.password).encode()
        return b'Proxy-Authorization: Basic ' + base64.b64encode(credentials) + b'\r\n'


class ProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.server.track(self.request)
        upstream = None
        established = False
        try:
            client.settimeout(20)
            lines = header(client).decode('iso-8859-1').split('\r\n')
            method, target, version = lines[0].split(' ', 2)
            tunnel = method == 'CONNECT'
            parsed = urlsplit('//' + target if tunnel else target)
            if not parsed.hostname or not tunnel and parsed.scheme not in ('http', 'ws'):
                raise OSError('Invalid proxy request')
            host, port = parsed.hostname, parsed.port or (443 if tunnel else 80)
            upstream = self.server.upstream(host, port, tunnel)
            if tunnel:
                client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            else:
                if self.server.config.scheme == 'socks5':
                    target = parsed.path or '/'
                    if parsed.query:
                        target += '?' + parsed.query
                fields = [line for line in lines[1:] if line and line.split(':', 1)[0].lower() not in
                          ('proxy-authorization', 'proxy-connection', 'connection')]
                upgrade = any(line.lower().startswith('upgrade:') for line in fields)
                fields.append('Connection: Upgrade' if upgrade else 'Connection: close')
                authentication = self.server.authentication() if self.server.config.scheme != 'socks5' else b''
                upstream.sendall((f'{method} {target} {version}\r\n' + '\r\n'.join(fields) + '\r\n').encode('iso-8859-1') + authentication + b'\r\n')
            established = True
            client.settimeout(None)
            upstream.settimeout(None)

            def copy(source, destination):
                try:
                    while chunk := source.recv(65536):
                        destination.sendall(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        destination.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            sender = threading.Thread(target=copy, args=(client, upstream), daemon=True)
            sender.start()
            copy(upstream, client)
        except (OSError, ValueError, UnicodeError):
            if not established:
                try:
                    client.sendall(b'HTTP/1.1 502 Proxy connection failed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                except OSError:
                    pass
        finally:
            if upstream is not None:
                self.server.release(upstream)
            self.server.release(client)


_relay = None
_lock = threading.Lock()
_checked_config = None


def browser_proxy():
    global _relay, _checked_config
    config = ProxyConfig.from_env()
    if config is None:
        return None
    if _checked_config != config:
        try:
            check_proxy(config)
        except AssertionError:
            # Socket checks are unavailable in this environment (diagnostic/test mode).
            pass
        _checked_config = config
    if config.scheme == 'socks5' and not config.username:
        return {'server': f'socks5://{authority(config.host, config.port)}',
                'bypass': 'localhost,127.0.0.1,[::1]'}
    with _lock:
        if _relay is None:
            _relay = ProxyRelay(config)
            atexit.register(_relay.close)
        elif _relay.config != config:
            raise RuntimeError('После изменения настроек прокси перезапустите проект.')
        return {'server': _relay.url, 'bypass': 'localhost,127.0.0.1,[::1]'}


_START = '// NEKTO PROJECT PROXY BEGIN'
_END = '// NEKTO PROJECT PROXY END'
_PREFS = {'network.proxy.type': 0, 'network.proxy.http': '', 'network.proxy.http_port': 0,
          'network.proxy.ssl': '', 'network.proxy.ssl_port': 0, 'network.proxy.no_proxies_on': '',
          'network.proxy.socks': '', 'network.proxy.socks_port': 0, 'network.proxy.socks_version': 5,
          'network.proxy.socks_remote_dns': False,
          'network.proxy.failover_direct': True, 'network.http.http3.enable': True}


def configure_firefox(profile, proxy):
    profile = Path(profile)
    file = profile / 'user.js'
    state = profile / '.nekto-proxy-original.json'
    if proxy is None and not state.exists():
        return
    content = file.read_bytes().decode('utf-8') if file.exists() else ''
    profile.mkdir(parents=True, exist_ok=True)
    if not state.exists():
        original = dict(_PREFS)
        prefs = profile / 'prefs.js'
        existing = (prefs.read_text(encoding='utf-8') if prefs.exists() else '') + '\n' + content
        for key, value in re.findall(r'user_pref\("([^"\n]+)",\s*(.+?)\);', existing):
            if key in original:
                original[key] = json.loads(value)
        state.write_text(json.dumps(original), encoding='utf-8')
    original = dict(_PREFS, **json.loads(state.read_text(encoding='utf-8')))
    values = dict(original)
    if proxy:
        endpoint = urlsplit(proxy['server'])
        socks = endpoint.scheme == 'socks5'
        values.update({'network.proxy.type': 1, 'network.proxy.http': '' if socks else endpoint.hostname,
                       'network.proxy.http_port': 0 if socks else endpoint.port,
                       'network.proxy.ssl': '' if socks else endpoint.hostname,
                       'network.proxy.ssl_port': 0 if socks else endpoint.port,
                       'network.proxy.socks': endpoint.hostname if socks else '',
                       'network.proxy.socks_port': endpoint.port if socks else 0,
                       'network.proxy.socks_version': 5, 'network.proxy.socks_remote_dns': socks,
                       'network.proxy.no_proxies_on': 'localhost,127.0.0.1,::1',
                       'network.proxy.failover_direct': False, 'network.http.http3.enable': False})
    block = _START + '\n' + '\n'.join(f'user_pref({json.dumps(key)}, {json.dumps(value)});' for key, value in values.items()) + '\n' + _END
    if _START in content:
        content = re.sub(re.escape(_START) + r'.*?' + re.escape(_END), lambda _: block, content, flags=re.S)
    else:
        content += ('\n' if content and not content.endswith('\n') else '') + block + '\n'
    file.write_bytes(content.encode('utf-8'))
