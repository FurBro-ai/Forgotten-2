import asyncio
import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
import re
from typing import Optional
from types import SimpleNamespace
from browser_proxy import browser_proxy
from proxy_manager import ProxyManager, create_proxy_manager_from_env, ProxyConfig, ProxyProvider, ProxyScheme
from browser_fingerprint import FingerprintConfig


ROOT = Path(__file__).resolve().parent


def unpacked_extension_dirs(directory):
    if not directory.is_dir():
        return ()
    candidates = (directory, *sorted(child for child in directory.iterdir() if child.is_dir()))
    return tuple(candidate for candidate in candidates if (candidate / 'manifest.json').is_file())


def runtime_paths():
    spec = importlib.util.find_spec('playwright')
    if spec is None or not spec.origin:
        raise RuntimeError('Playwright не установлен. Запустите setup.bat или setup.sh.')
    driver = Path(spec.origin).parent / 'driver'
    node = driver / ('node.exe' if os.name == 'nt' else 'node')
    package = driver / 'package'
    if not node.is_file() or not (package / 'index.js').is_file():
        raise RuntimeError('Повреждён runtime Playwright. Повторите установку зависимостей.')
    return node, package


def chromium_executable():
    node, package = runtime_paths()
    try:
        result = subprocess.run(
            [str(node), '-e', 'process.stdout.write(require(process.argv[1]).chromium.executablePath())', str(package)],
            check=True, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('Не удалось определить Chromium из runtime Playwright. Повторите установку зависимостей.') from exc
    executable = result.stdout.strip()
    if not executable or not Path(executable).is_absolute():
        raise RuntimeError('Playwright вернул некорректный путь к Chromium.')
    return Path(executable)


def ensure_extension_chromium():
    executable = chromium_executable()
    command = [sys.executable, '-m', 'playwright', 'install', 'chromium', '--no-shell']
    command_text = subprocess.list2cmdline(command) if os.name == 'nt' else shlex.join(command)
    if not executable.is_file():
        print('- Chromium для расширений отсутствует. Устанавливаем сборку для текущего Playwright...', flush=True)
        try:
            subprocess.run(command, check=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(
                f'Не удалось установить Chromium. Проверьте доступ к серверам загрузки Playwright и свободное место. '
                f'Повторите команду: {command_text}') from exc
        executable = chromium_executable()
        if not executable.is_file():
            raise RuntimeError(
                f'Установка Playwright завершилась, но Chromium не найден: {executable}. '
                f'Повторите под тем же пользователем: {command_text}')
    if os.name != 'nt' and not os.access(executable, os.X_OK):
        raise RuntimeError(f'Chromium найден, но файл недоступен для запуска: {executable}. Проверьте права доступа.')
    return str(executable)


class WorkerCommandError(RuntimeError):
    def __init__(self, message, kind='Error'):
        super().__init__(message)
        self.kind = kind


class BrowserWorker:
    def __init__(self, journal=None, proxy_manager: Optional[ProxyManager] = None, browser_index: int = 0):
        self.journal = journal
        self.proxy_manager = proxy_manager
        self.browser_index = browser_index
        self.process = None
        self.pending = {}
        self.sequence = 0
        self.write_lock = asyncio.Lock()
        self.reader = self.errors = None
        self.closed = False
        self.sessions_closed = set()
        self.qa_pending = {}

    def event(self, name, **fields):
        if self.journal:
            self.journal.emit(name, **fields)

    async def start(self):
        if self.process is not None:
            raise RuntimeError('IPC worker уже запускался.')
        node, package = runtime_paths()
        environment = {key: value for key,value in os.environ.items() if not re.search(r'(?i)TOKEN|SECRET|PASSWORD|API_KEY', key)}
        self.process = await asyncio.create_subprocess_exec(str(node), str(ROOT/'browser_worker.cjs'), str(package),
                                                           stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                           stderr=asyncio.subprocess.PIPE, env=environment, limit=524288)
        self.reader = asyncio.create_task(self._read())
        self.errors = asyncio.create_task(self._stderr())
        try:
            return await self.call('ping', timeout=60)
        except BaseException:
            await self.close()
            raise

    async def _read(self):
        failure = RuntimeError('Локальное соединение с браузерным worker закрыто.')
        try:
            while line := await self.process.stdout.readline():
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError('Invalid IPC response')
                if 'event' in record:
                    name = record.pop('event')
                    if name == 'browser.context_closed' or name == 'browser.page_closed' and record.get('primary',True):
                        self.sessions_closed.add(record.get('source'))
                        self.qa_pending.pop(record.get('source'), None)
                    if name.startswith('qa.captcha_'):
                        if record.get('blocked') and record.get('status') != 'aborted':
                            self.qa_pending[record.get('source')] = record
                        else:
                            self.qa_pending.pop(record.get('source'), None)
                    self.event(name, **record)
                    continue
                future = self.pending.get(record.get('id'))
                if future and not future.done():
                    error = record.get('error')
                    if error:
                        future.set_exception(WorkerCommandError(error.get('message','Browser command failed'), error.get('type','Error')))
                    else:
                        future.set_result(record.get('result'))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure = exc
            self.event('ipc.reader_error', error_type=type(exc).__name__, message=str(exc))
        finally:
            self.closed = True
            self.qa_pending.clear()
            self.event('ipc.closed')
            for future in tuple(self.pending.values()):
                if not future.done():
                    future.set_exception(failure)

    async def _stderr(self):
        while chunk := await self.process.stderr.read(4096):
            self.event('browser.worker_stderr', message=chunk.decode('utf-8','replace')[:2048])

    async def call(self, method, args=None, timeout=12):
        deadline = asyncio.get_running_loop().time() + timeout
        for attempt in range(4):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError('Истекло время ожидания локальной очереди команд.')
            try:
                return await self._call_once(method, args, timeout=remaining)
            except WorkerCommandError as exc:
                delay = 2 ** attempt
                if exc.kind != 'QueueBusy' or attempt >= 3 or deadline - asyncio.get_running_loop().time() <= delay:
                    raise
                self.event('ipc.command_retry', method=method, retry=attempt + 1, delay_seconds=delay,
                           reason='worker rejected command before dispatch')
                await asyncio.sleep(delay)

    async def _call_once(self, method, args=None, timeout=12):
        if self.closed or not self.process or self.process.returncode is not None:
            raise RuntimeError('Браузерный worker недоступен.')
        if len(self.pending) >= 64:
            raise RuntimeError('Очередь IPC занята. Дождитесь предыдущих действий.')
        self.sequence += 1
        number = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[number] = future
        try:
            data = json.dumps({'id':number, 'method':method, 'args':args or {}}, ensure_ascii=False).encode()+b'\n'
            if len(data) > 10485760:
                raise ValueError('Команда IPC превышает допустимый размер.')
            async with asyncio.timeout(timeout):
                async with self.write_lock:
                    self.process.stdin.write(data)
                    await self.process.stdin.drain()
                return await future
        except Exception as exc:
            self.event('ipc.command_error', method=method, operation=number, error_type=type(exc).__name__, message=str(exc),
                       outcome='unconfirmed' if isinstance(exc, TimeoutError) else 'failed')
            raise
        finally:
            self.pending.pop(number, None)
            if not future.done():
                future.cancel()

    async def launch(self, session, *, profile, executable=None, private=False, headless=False, audio_environment=None, microphone=None, origin=None, diagnostics=False, qa_mode=None, low_memory=None, extension_dirs=(), proxy=None, fingerprint=None):
        if qa_mode is None:
            qa_mode = os.getenv('QA_MODE','false').strip().lower() == 'true'
        if low_memory is None:
            low_memory = os.getenv('KAPITOSHKA_LOW_MEMORY', 'true' if sys.platform.startswith('linux') else 'false').strip().lower() == 'true'
        if audio_environment is not None:
            audio_environment = {key:value for key,value in audio_environment.items() if key in ('PULSE_SINK','PULSE_SOURCE')}
        
        # Get proxy from proxy manager if available, otherwise fall back to legacy browser_proxy
        if proxy is None:
            if self.proxy_manager:
                proxy = self.proxy_manager.get_playwright_proxy(self.browser_index)
                if proxy is None:
                    raise RuntimeError('Прокси недоступен. Запуск браузера остановлен.')
            else:
                # Do not swallow proxy errors: running without a configured proxy is not allowed.
                proxy = await asyncio.to_thread(browser_proxy)
        
        if fingerprint is None:
            if self.proxy_manager:
                fingerprint = self.proxy_manager.get_fingerprint(self.browser_index)
            else:
                fingerprint = None
        
        # Preflight: fail fast when the assigned proxy is unreachable.
        if self.proxy_manager:
            proxy_config = self.proxy_manager.get_proxy_for_browser(self.browser_index)
            if proxy_config is not None:
                try:
                    healthy, _ = await self.proxy_manager.check_proxy_health(proxy_config)
                except Exception:
                    healthy = False
                if not healthy:
                    # Try one automatic rotation before failing.
                    try:
                        await self.proxy_manager._switch_proxy_for_browser(self.browser_index, reason='failures')
                        proxy_config = self.proxy_manager.get_proxy_for_browser(self.browser_index)
                        if proxy_config is not None:
                            healthy, _ = await self.proxy_manager.check_proxy_health(proxy_config)
                    except Exception:
                        healthy = False
                    if healthy:
                        proxy = self.proxy_manager.get_playwright_proxy(self.browser_index)
                    else:
                        raise RuntimeError('Прокси недоступен. Запуск браузера остановлен.')

        # Prepare fingerprint configuration for browser worker
        fingerprint_config = None
        if fingerprint:
            if isinstance(fingerprint, dict):
                fingerprint_config = fingerprint
            elif hasattr(fingerprint, 'to_dict'):
                fingerprint_config = fingerprint.to_dict()
            else:
                fingerprint_config = fingerprint
        
        result = await self.call('launch', dict(session=session,profile=str(profile),executable=executable,
                                              private=private,headless=headless,audioEnvironment=audio_environment,
                                              microphone=microphone,origin=origin,diagnostics=diagnostics,qaMode=bool(qa_mode),lowMemory=bool(low_memory),
                                              extensionDirs=[str(directory) for directory in extension_dirs],proxy=proxy,
                                              fingerprint=fingerprint_config), timeout=220)
        self.sessions_closed.discard(session)
        return result

    async def close(self):
        if self.process is None:
            return
        try:
            if not self.closed and self.process.returncode is None:
                try:
                    await self.call('shutdown', timeout=10)
                except Exception as exc:
                    self.event('ipc.shutdown_error', error_type=type(exc).__name__)
            if self.process.stdin:
                self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=5)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()
        finally:
            self.closed = True
            for task in (self.reader, self.errors):
                if task and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in (self.reader,self.errors) if task), return_exceptions=True)


class IPCElements:
    def __init__(self, page, spec):
        self.page, self.spec = page, spec

    def or_(self, other):
        return IPCElements(self.page, dict(kind='or',left=self.spec,right=other.spec))

    def filter(self, *, has_text):
        return IPCElements(self.page, dict(kind='filter',parent=self.spec,pattern=has_text.pattern,flags='i' if has_text.flags & re.I else ''))

    def get_by_role(self, role, name):
        return IPCElements(self.page, dict(kind='childRole',parent=self.spec,role=role,pattern=name.pattern,flags='i' if name.flags & re.I else ''))

    @property
    def first(self):
        return IPCElements(self.page,dict(kind='nth',parent=self.spec,index=0))

    async def invoke(self, operation, **kwargs):
        return await self.page.worker.call('locator', dict(session=self.page.session,spec=self.spec,operation=operation,**kwargs))

    async def count(self):
        return await self.invoke('count')

    async def all(self):
        return [IPCElements(self.page,dict(kind='nth',parent=self.spec,index=index)) for index in range(await self.count())]

    async def is_visible(self):
        return await self.invoke('visible')

    async def is_enabled(self):
        return await self.invoke('enabled')

    async def inner_text(self, **kwargs):
        return await self.invoke('text')

    async def input_value(self):
        return await self.invoke('value')

    async def click(self, **kwargs):
        try:
            return await self.invoke('click', timeout=kwargs.get('timeout',4000))
        except (TimeoutError, WorkerCommandError) as exc:
            if isinstance(exc, WorkerCommandError) and exc.kind != 'ActionUnconfirmed':
                raise
            from main import BrowserActionUnconfirmed
            raise BrowserActionUnconfirmed('Playwright не подтвердил нажатие; ожидаем состояние сайта.') from exc


class IPCPage:
    microphone_timeout = 35

    def __init__(self, worker, session):
        self.worker, self.session = worker, session

    @property
    def websocket(self):
        return SimpleNamespace(closed=self.worker.closed or self.session in self.worker.sessions_closed)

    def locator(self, selector):
        return IPCElements(self, dict(kind='css',selector=selector))

    def get_by_role(self, role, name):
        return IPCElements(self, dict(kind='role',role=role,pattern=name.pattern,flags='i' if name.flags & re.I else ''))

    async def read_call_status(self):
        return await self.worker.call('snapshot', dict(session=self.session))

    async def read_partner_settings(self):
        return await self.worker.call('read', dict(session=self.session, kind='settings'), timeout=2)

    async def wait_for_manual_captcha(self):
        return await self.worker.call('wait_manual_captcha', dict(session=self.session), timeout=125)

    async def recheck_manual_captcha(self):
        return await self.worker.call('recheck_manual_captcha', dict(session=self.session), timeout=5)

    async def reload(self, **kwargs):
        await self.worker.call('reload', dict(session=self.session), timeout=70)

    async def recover_connection(self, outage):
        return await self.worker.call('recover_connection', dict(session=self.session, outage=outage), timeout=70)

    async def goto(self, url, **kwargs):
        await self.worker.call('goto', dict(session=self.session,url=url), timeout=185)

    async def select_microphone(self, name, origin, *, force=False):
        if sys.platform == 'linux' and not self.websocket.closed:
            return 'system-default'
        return await self.worker.call('microphone',dict(session=self.session,name=name,origin=origin,force=force),timeout=35)

    async def evaluate(self, expression, *args):
        if expression in ('() => document.readyState','document.readyState'):
            return await self.worker.call('read',dict(session=self.session,kind='readyState'))
        if 'const groups={my_gender:' in expression:
            return await self.read_partner_settings()
        selected = re.search(r'document.querySelectorAll\(("(?:[^"\\]|\\.)*")\)\[(\d+)\]',expression)
        if selected:
            kind = 'selected' if '.classList.contains("checked")' in expression else 'disabled'
            return await self.worker.call('read',dict(session=self.session,kind=kind,selector=json.loads(selected[1]),index=int(selected[2])))
        for selector, key in (('.callScreen.callFinished','finished'),('.callScreen:not(.callFinished)','connected'),('.chat-step.scan','searching')):
            if selector in expression:
                return (await self.read_call_status())[key]
        raise RuntimeError('Неподдерживаемое чтение DOM. Произвольный JavaScript через IPC отключён.')
