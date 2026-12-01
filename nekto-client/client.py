"""Консольный клиент анонимного чата nekto.me.

Один токен, один собеседник, капча решается руками. Никакой автоматики:
капча не распознаётся и не отправляется программой.

Запуск: python client.py --config config.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import socketio

ROOT = Path(__file__).resolve().parent
DEFAULT_LOG_DIR = ROOT / 'logs'
CLIENT_VERSION = 14

log = logging.getLogger('nekto')


# --- конфигурация -----------------------------------------------------------

@dataclass
class Timeouts:
    connect: float = 20.0
    auth: float = 20.0
    search: float = 180.0
    send: float = 15.0


@dataclass
class Reconnect:
    attempts: int = 5
    base_delay: float = 2.0
    max_delay: float = 30.0


@dataclass
class Search:
    topic: str = 'talk'
    my_sex: str = ''
    my_age: str = ''
    wish_sexes: list = field(default_factory=list)
    wish_ages: list = field(default_factory=list)


@dataclass
class Config:
    token: str
    user_agent: str
    server: str = 'https://im.nekto.me'
    socket_path: str = '/socket.io'
    timezone: str = 'Europe/Moscow'
    locale: str = 'ru'
    log_dir: Path = DEFAULT_LOG_DIR
    search: Search = field(default_factory=Search)
    timeouts: Timeouts = field(default_factory=Timeouts)
    reconnect: Reconnect = field(default_factory=Reconnect)
    start_search: bool = True
    search_timeout: float = 90.0


class ConfigError(RuntimeError):
    pass


def load_config(path: Path) -> Config:
    if not path.is_file():
        raise ConfigError(f'Нет файла конфигурации: {path}. Скопируйте config.example.json в config.json.')
    try:
        # utf-8-sig: Блокнот и PowerShell сохраняют JSON с BOM, обычный utf-8 на нём падает.
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as error:
        raise ConfigError(f'config.json: некорректный JSON — {error}') from error

    token = str(raw.get('token') or '').strip()
    user_agent = str(raw.get('user_agent') or '').strip()
    if not token or token.lower().startswith('<'):
        raise ConfigError('В config.json не заполнен token. Как его взять — см. README.')
    if ' ' not in user_agent or 'Mozilla' not in user_agent:
        raise ConfigError('В config.json нужен user_agent того браузера, из которого взят токен.')

    search_raw = raw.get('search') or {}
    search = Search(
        topic=str(search_raw.get('topic') or 'talk'),
        my_sex=str(search_raw.get('my_sex') or ''),
        my_age=str(search_raw.get('my_age') or ''),
        wish_sexes=list(search_raw.get('wish_sexes') or []),
        wish_ages=list(search_raw.get('wish_ages') or []),
    )
    # Сервер называет темы communication / adult / role (видно в его же конфиге в notice).
    # Старые имена из стора сайта принимаем как синонимы, чтобы конфиг не спотыкался.
    aliases = {'talk': 'communication', 'communication': 'communication',
               'adult': 'adult', 'roles': 'role', 'role': 'role'}
    if search.topic not in aliases:
        raise ConfigError('search.topic: допустимо communication, adult или role.')
    search.topic = aliases[search.topic]

    timeouts_raw = raw.get('timeouts') or {}
    reconnect_raw = raw.get('reconnect') or {}
    timeouts = Timeouts(**{k: float(v) for k, v in timeouts_raw.items() if k in Timeouts.__dataclass_fields__})
    reconnect = Reconnect(**{k: type(getattr(Reconnect(), k))(v)
                             for k, v in reconnect_raw.items() if k in Reconnect.__dataclass_fields__})

    search_timeout = float(raw.get('search_timeout') or 90)

    return Config(
        token=token,
        search_timeout=search_timeout,
        user_agent=user_agent,
        server=str(raw.get('server') or 'https://im.nekto.me'),
        socket_path=str(raw.get('socket_path') or '/socket.io'),
        timezone=str(raw.get('timezone') or 'Europe/Moscow'),
        locale=str(raw.get('locale') or 'ru'),
        log_dir=Path(raw.get('log_dir') or DEFAULT_LOG_DIR),
        search=search,
        timeouts=timeouts,
        reconnect=reconnect,
    )


# --- вспомогательное --------------------------------------------------------

def setup_logging(log_dir: Path) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    file_path = log_dir / 'session.log'
    log.setLevel(logging.DEBUG)
    log.handlers.clear()

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter('%(asctime)s  %(message)s', '%H:%M:%S'))

    to_file = logging.FileHandler(file_path, encoding='utf-8')
    to_file.setLevel(logging.DEBUG)
    to_file.setFormatter(logging.Formatter('%(asctime)s %(levelname)-7s %(message)s', '%Y-%m-%d %H:%M:%S'))

    log.addHandler(console)
    log.addHandler(to_file)
    return file_path


def meta(config: Config) -> dict:
    return {
        'version': CLIENT_VERSION,
        't': int(time.time() * 1000),
        'timeZone': config.timezone,
        'locale': config.locale,
        'isTouch': False,
        'safari': False,
    }


def parse_range(value) -> list:
    """«22-25», «22,25», «22 25» или [22, 25] -> [22, 25]."""
    if isinstance(value, (list, tuple)):
        numbers = [int(v) for v in value]
    else:
        text = str(value).replace('-', ' ').replace(',', ' ')
        numbers = [int(part) for part in text.split() if part.strip()]
    if len(numbers) != 2:
        raise ConfigError(f'Возрастной диапазон должен состоять из двух чисел, получено: {value!r}')
    low, high = sorted(numbers)
    if not 0 <= low <= high <= 100:
        raise ConfigError(f'Возрастной диапазон вне 0..100: {value!r}')
    return [low, high]


def build_search_payload(search: Search) -> dict:
    """Собирает пакет search.run ровно в той форме, что и клиент сайта.

    В бандле нет поля topic: тема передаётся флагами isAdult и role, возраст уходит
    массивом [от, до], пол собеседника — одним значением wishSex (null при нескольких).
    """
    payload = {}
    if search.topic == 'adult':
        payload['isAdult'] = True
    elif search.topic == 'role':
        payload['role'] = True

    if search.my_sex:
        payload['mySex'] = search.my_sex
        if search.my_age:
            payload['myAge'] = parse_range(search.my_age)
        if len(search.wish_sexes) > 1:
            payload['wishSex'] = None
        elif search.wish_sexes:
            payload['wishSex'] = search.wish_sexes[0]
        payload['wishAge'] = [parse_range(age) for age in search.wish_ages] if search.wish_ages else []
    return payload


class PeerInfo:
    def __init__(self, payload: dict | None = None):
        payload = payload or {}
        self.raw = payload
        self.dialog_id = payload.get('dialogId') or payload.get('dialog') or payload.get('id')
        self.sex = payload.get('sex') or payload.get('peerSex') or ''
        self.age = payload.get('age') or payload.get('peerAge') or ''


# --- клиент -----------------------------------------------------------------

class ChatClient:
    def __init__(self, config: Config):
        self.config = config
        self.sio = socketio.AsyncClient(
            reconnection=False,
            logger=False,
            engineio_logger=False,
            request_timeout=config.timeouts.connect,
        )
        self.authenticated = asyncio.Event()
        self.auth_failed = asyncio.Event()
        self.auth_error = ''
        self.dialog_opened = asyncio.Event()
        self.search_started = asyncio.Event()
        self.dialog_id = None
        self.peer = None
        self.messages_sent = 0
        self.messages_received = 0
        self.captcha_required = False
        self.closing = False
        self._stdin_task = None
        self._watchdog = None

        self._register_handlers()

    # --- сокетные обработчики ---

    def _register_handlers(self):

        @self.sio.event
        async def connect():
            log.info('соединение установлено (sid=%s)', self.sio.get_sid())
            await self._send_auth()

        @self.sio.event
        async def disconnect(reason=None):
            log.warning('соединение закрыто: %s', reason or 'без причины')
            self.authenticated.clear()
            self.dialog_opened.clear()

        @self.sio.event
        async def connect_error(data=None):
            log.error('ошибка подключения: %s', data)

        @self.sio.on('*')
        async def catch_all(event, data=None):
            await self._on_event(event, data)

    async def _on_event(self, event: str, data):
        """Разворачивает конверт notice и отдаёт событие по настоящему имени.

        Сервер отвечает на действия событием notice с полем notice: "<тип>", например
        {"notice": "search.success", "data": {}}. Поэтому тип берётся из поля, а не из
        имени пакета, иначе поиск, диалог и сообщения все выглядели бы как «notice».
        """
        log.debug('<= %s %s', event, json.dumps(data, ensure_ascii=False)[:4000])

        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {}

        if event == 'notice' and isinstance(data, dict) and isinstance(data.get('notice'), str):
            kind = data['notice']
            payload = data.get('data') if isinstance(data.get('data'), dict) else {}
            if kind == 'error.code':
                await self._on_notice(data)
                return
            if kind == 'auth':
                await self._on_notice(data)
                return
            event, data = kind, payload

        payload = data if isinstance(data, dict) else {}

        if event == 'notice':
            await self._on_notice(data)
        elif event == 'auth.successToken':
            self.authenticated.set()
            log.info('токен принят сервером')
        elif event == 'search.success':
            # Это подтверждение «поиск запущен», а не «собеседник найден»:
            # на сайте оно переключает экран на «Ищу собеседника».
            self.search_started.set()
            log.info('поиск запущен, жду собеседника…')
        elif event == 'search.out':
            log.info('выведен из поиска')
        elif event == 'dialog.opened':
            self.peer = PeerInfo(payload)
            self.dialog_id = self.peer.dialog_id
            self.dialog_opened.set()
            who = ' '.join(str(v) for v in (self.peer.sex, self.peer.age) if v)
            log.info('--- диалог открыт%s', f' ({who})' if who else '')
        elif event == 'dialog.closed':
            closer = payload.get('close')
            log.info('--- диалог закрыт%s', '' if closer is None else f' (инициатор: {closer})')
            self.dialog_id = None
            self.peer = None
            self.dialog_opened.clear()
        elif event == 'dialog.typing':
            log.info('собеседник печатает…')
        elif event == 'messages.new':
            self._on_message(payload)
        elif event.startswith('captcha') or 'captcha' in event.lower():
            self._on_captcha(event, payload)
        elif event.startswith('error_'):
            await self._on_error(event, payload)
        else:
            log.debug('необработанное событие %s', event)

    async def _on_notice(self, raw):
        text = None
        if isinstance(raw, str):
            text = raw
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = None
            raw = parsed if isinstance(parsed, dict) else {}
        if not isinstance(raw, dict):
            raw = {}
        kind = raw.get('notice') if isinstance(raw.get('notice'), str) else None
        notice = raw.get('notice') if isinstance(raw.get('notice'), dict) else raw
        data = notice.get('data') if isinstance(notice.get('data'), dict) else notice
        info = data.get('tokenInfo') or {}

        if kind == 'error.code':
            code = data.get('id')
            description = str(data.get('description') or 'без описания')
            log.error('сервер вернул ошибку %s: %s', code, description)
            if code in (424, 401, 403):
                self.auth_error = f'сервер отклонил токен: {description} (код {code})'
                self.auth_failed.set()
            return
        if not info and text and 'captcha' in text.lower():
            log.warning('сервер просит капчу в notice: %s', text[:300])
            return
        if info.get('authToken'):
            if info['authToken'] != self.config.token:
                log.warning('сервер выдал другой токен — значит текущий не был принят как известный')
            self.authenticated.set()
            log.info('авторизация пройдена (id=%s)', data.get('id'))
        for key in ('message', 'text', 'error'):
            if notice.get(key):
                log.info('сервер: %s', notice[key])

    def _on_message(self, payload):
        self.messages_received += 1
        text = payload.get('message') or payload.get('text') or payload.get('body')
        if text is None:
            log.info('[собеседник] %s', json.dumps(payload, ensure_ascii=False)[:500])
            return
        author = payload.get('from') or payload.get('userId') or payload.get('sender')
        mine = author is not None and self.dialog_id is not None and author == self.dialog_id
        if payload.get('my') is True or payload.get('self') is True:
            mine = True
        prefix = 'я' if mine else 'собеседник'
        if mine:
            return
        log.info('[%s] %s', prefix, text)

    def _on_captcha(self, event, payload):
        self.captcha_required = True
        log.warning('--- ТРЕБУЕТСЯ КАПЧА (%s) ---', event)
        log.warning('сырые данные: %s', json.dumps(payload, ensure_ascii=False)[:800])
        log.warning('капча решается вручную: откройте https://nekto.me/chat в браузере,')
        log.warning('решите её там и перезапустите клиент. Автоматического решения здесь нет.')

    async def _on_error(self, event, payload):
        code = event.split('_', 1)[-1]
        text = {
            '205': 'диалог закрыт другой стороной',
            '602': 'слишком частый поиск, подождите',
            '606': 'вы забанены в чате',
        }.get(code, 'ошибка сервера')
        log.error('сервер вернул %s: %s', event, text)
        if code == '606':
            self.closing = True

    # --- сетевые шаги ---

    async def _send_auth(self):
        payload = {'action': 'auth.sendToken', 'token': self.config.token, **meta(self.config)}
        await self._emit(payload, 'авторизация')

    async def _emit(self, payload: dict, what: str):
        try:
            await asyncio.wait_for(self.sio.emit('action', payload), timeout=self.config.timeouts.send)
            log.debug('=> %s', json.dumps(payload, ensure_ascii=False)[:2000])
        except asyncio.TimeoutError:
            log.error('%s: сервер не принял пакет за %.0f с', what, self.config.timeouts.send)
            raise
        except Exception as error:
            log.error('%s: %s', what, error)
            raise

    async def wait_authenticated(self):
        waiting = [asyncio.create_task(self.authenticated.wait()),
                   asyncio.create_task(self.auth_failed.wait())]
        done, pending = await asyncio.wait(
            waiting, timeout=self.config.timeouts.auth, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()

        if self.auth_error:
            raise RuntimeError(self.auth_error)
        if not done:
            raise RuntimeError(
                'сервер не подтвердил токен за %.0f с. Проверьте, что user_agent совпадает '
                'с браузером, из которого взят токен, и что токен ещё жив.' % self.config.timeouts.auth)

    async def search(self):
        payload = {'action': 'search.run', **build_search_payload(self.config.search), **meta(self.config)}
        self.search_started.clear()
        await self._emit(payload, 'запуск поиска')
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.create_task(self._search_watchdog())
        log.info('ищу собеседника (тема %s)…', self.config.search.topic)

    async def _search_watchdog(self):
        """Говорит прямо, если поиск подтверждён, а собеседник так и не пришёл."""
        limit = self.config.search_timeout
        try:
            await asyncio.wait_for(self.dialog_opened.wait(), timeout=limit)
        except asyncio.TimeoutError:
            self.search_started.clear()
            log.warning('поиск идёт %.0f с, но собеседник не пришёл.', limit)
            log.warning('Чаще всего это значит, что сервер ждёт капчу: откройте')
            log.warning('https://nekto.me/chat/, решите её там и перезапустите клиент.')
            log.warning('Если капчи нет — попробуйте другие фильтры пола или возраста.')
        except asyncio.CancelledError:
            pass

    async def leave_dialog(self):
        if self.dialog_id is None:
            return
        await self._emit({'action': 'anon.leaveDialog', 'dialogId': self.dialog_id}, 'завершение диалога')
        log.info('диалог завершён')
        self.dialog_id = None
        self.dialog_opened.clear()

    async def stop_search(self):
        await self._emit({'action': 'search.sendOut'}, 'выход из поиска')

    async def send_message(self, text: str):
        if not self.dialog_id:
            log.warning('сейчас нет диалога — сообщение не отправлено')
            return
        payload = {
            'action': 'anon.message',
            'dialogId': self.dialog_id,
            'message': text,
            'randomId': random.randint(1, 2 ** 31 - 1),
            'fileId': None,
        }
        await self._emit(payload, 'отправка сообщения')
        self.messages_sent += 1
        log.info('[я] %s', text)

    # --- цикл ---

    async def _stdin_loop(self):
        loop = asyncio.get_running_loop()
        while not self.closing:
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
            except (OSError, RuntimeError):
                return
            if not line:
                return
            text = line.strip()
            if not text:
                continue
            try:
                await self._handle_input(text)
            except Exception as error:
                log.error('команда не выполнена: %s', error)

    async def _handle_input(self, text: str):
        lowered = text.lower()
        if lowered in ('/quit', '/exit', '/q'):
            self.closing = True
            return
        if lowered in ('/next', '/n'):
            await self.leave_dialog()
            await self.search()
            return
        if lowered in ('/stop', '/s'):
            await self.stop_search()
            return
        if lowered in ('/status', '/who'):
            log.info('диалог: %s, отправлено: %d, получено: %d',
                     self.dialog_id or 'нет', self.messages_sent, self.messages_received)
            return
        if text.startswith('/'):
            log.info('команды: /next — следующий собеседник, /stop — выйти из поиска, '
                     '/status — состояние, /quit — выход')
            return
        await self.send_message(text)

    async def _connect_once(self):
        headers = {'User-Agent': self.config.user_agent}
        await asyncio.wait_for(
            self.sio.connect(
                self.config.server,
                headers=headers,
                socketio_path=self.config.socket_path.strip('/'),
                transports=['websocket', 'polling'],
                wait_timeout=self.config.timeouts.connect,
            ),
            timeout=self.config.timeouts.connect + 5,
        )

    async def run(self):
        attempt = 0
        while not self.closing:
            try:
                await self._connect_once()
                await self.wait_authenticated()
                await self._emit({'action': 'online.track', 'on': True}, 'online.track')
                if self.config.start_search:
                    await self.search()
                else:
                    log.info('поиск не запускается (--no-search), статус: подключён и авторизован')

                self._stdin_task = asyncio.create_task(self._stdin_loop())
                try:
                    while not self.closing and self.sio.connected:
                        await asyncio.sleep(0.5)
                finally:
                    self._stdin_task.cancel()

                if self.closing:
                    break
                log.warning('соединение потеряно')
            except (KeyboardInterrupt, asyncio.CancelledError):
                raise
            except Exception as error:
                log.error('%s', error)

            # Перед повтором обязательно рвём соединение: иначе следующий connect
            # вернёт "Already connected" и попытка сгорит впустую.
            if self.sio.connected:
                try:
                    await asyncio.wait_for(self.sio.disconnect(), timeout=5)
                except Exception:
                    pass

            attempt += 1
            if attempt > self.config.reconnect.attempts:
                log.error('переподключений больше нет (%d попыток) — выхожу', self.config.reconnect.attempts)
                break
            delay = min(self.config.reconnect.base_delay * (2 ** (attempt - 1)),
                        self.config.reconnect.max_delay)
            log.info('переподключение %d/%d через %.0f с',
                     attempt, self.config.reconnect.attempts, delay)
            await asyncio.sleep(delay)

    async def shutdown(self):
        self.closing = True
        try:
            if self.sio.connected:
                try:
                    await asyncio.wait_for(self.leave_dialog(), timeout=5)
                except Exception:
                    pass
                await asyncio.wait_for(self.sio.disconnect(), timeout=5)
        except Exception as error:
            log.debug('при закрытии: %s', error)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Консольный клиент анонимного чата nekto.me')
    parser.add_argument('--config', default=str(ROOT / 'config.json'), help='путь к config.json')
    parser.add_argument('--no-search', action='store_true',
                        help='подключиться и авторизоваться, но не начинать поиск')
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    try:
        config = load_config(Path(args.config))
        config.start_search = not args.no_search
    except ConfigError as error:
        print(f'[ERROR] {error}', file=sys.stderr)
        return 2

    log_file = setup_logging(config.log_dir)
    log.info('лог: %s', log_file)

    client = ChatClient(config)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    task = loop.create_task(client.run())

    def stop(signame):
        log.info('получен %s, закрываюсь', signame)
        loop.call_soon_threadsafe(task.cancel)

    for name in ('SIGINT', 'SIGTERM'):
        try:
            loop.add_signal_handler(getattr(signal, name), stop, name)
        except (NotImplementedError, AttributeError):
            signal.signal(getattr(signal, name), lambda *_: stop(name))

    try:
        loop.run_until_complete(task)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        try:
            loop.run_until_complete(client.shutdown())
        except Exception:
            pass
        loop.close()

    log.info('сессия завершена: отправлено %d, получено %d',
             client.messages_sent, client.messages_received)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
