"""Linux system audio and process support. No code is injected into web pages."""
from __future__ import annotations

import asyncio
from collections import deque
import hashlib
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import shlex
import signal
import subprocess
import threading
import time

import numpy as np

log = logging.getLogger(__name__)
SAMPLES = 960
SILENCE = bytes(SAMPLES * 2)


async def terminal_input(prompt):
    """Cancellable input: no executor thread remains blocked after SIGTERM/SIGHUP."""
    import sys
    print(prompt, end='', flush=True)
    try:
        descriptor = sys.stdin.fileno()
    except (OSError, ValueError):
        return ''
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    pending = bytearray()
    def ready():
        if future.done():
            return
        try:
            data = os.read(descriptor, 1)
            if not data:
                raise EOFError('Ввод терминала закрыт.')
            if data == b'\n':
                future.set_result(pending.decode('utf-8', 'replace'))
            else:
                pending.extend(data)
        except Exception as exc:
            future.set_exception(exc)
    loop.add_reader(descriptor, ready)
    try:
        return await future
    finally:
        loop.remove_reader(descriptor)


def close_browser(process):
    # Firefox was launched with start_new_session=True. Its group is project-owned.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=3)


class AudioServerUnavailable(RuntimeError):
    pass


def pulse(*arguments, json_output=False):
    command = ['pactl'] + (['--format=json'] if json_output else []) + list(arguments)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=8,
                                env=dict(os.environ, LC_ALL='C'))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioServerUnavailable('Аудиосервер не ответил вовремя. Подключение будет проверено повторно.') from exc
    if result.returncode and 'connection refused' in result.stderr.lower():
        if recover_user_audio():
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=8,
                                        env=dict(os.environ, LC_ALL='C'))
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise AudioServerUnavailable('Аудиосервер не ответил после восстановления.') from exc
    if result.returncode:
        if 'connection refused' in result.stderr.lower():
            detail = ('выделенный аудиосервер временно недоступен. Ожидается восстановление.'
                      if os.environ.get('KAPITOSHKA_PRIVATE_AUDIO') == '1' else
                      'подключение отклонено. Проверьте PULSE_SERVER или запустите через bash start.sh.')
            raise AudioServerUnavailable(f'PulseAudio/PipeWire: {detail}')
        else:
            detail = ' '.join(result.stderr.split())[:300] or 'команда не выполнена'
        raise RuntimeError(f'PulseAudio/PipeWire: {detail}')
    if json_output:
        try:
            value = json.loads(result.stdout)
            if not isinstance(value, list):
                raise ValueError('Expected an array')
            return value
        except ValueError as exc:
            raise RuntimeError('Аудиосервер вернул некорректное состояние устройств.') from exc
    return result.stdout.strip()


_audio_recovery_lock = threading.Lock()
_audio_recovery_after = 0.0


def recover_user_audio():
    global _audio_recovery_after
    server = os.environ.get('PULSE_SERVER', '')
    runtime = os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}' if hasattr(os, 'getuid') else '')
    expected = str(Path(runtime) / 'pulse' / 'native')
    if server and server not in (expected, 'unix:' + expected):
        return False
    if not shutil.which('pulseaudio'):
        return False
    with _audio_recovery_lock:
        try:
            probe = subprocess.run(['pactl', 'info'], capture_output=True, text=True, timeout=3,
                                   env=dict(os.environ, LC_ALL='C'))
            if probe.returncode == 0:
                return True
            now = time.monotonic()
            if now < _audio_recovery_after:
                return False
            _audio_recovery_after = now + 30
            result = subprocess.run(['pulseaudio', '--start', '--exit-idle-time=-1'],
                                    capture_output=True, text=True, timeout=8,
                                    env=dict(os.environ, LC_ALL='C'))
            if result.returncode:
                return False
            probe = subprocess.run(['pactl', 'info'], capture_output=True, text=True, timeout=3,
                                   env=dict(os.environ, LC_ALL='C'))
            if probe.returncode:
                return False
            log.warning('PulseAudio перестал отвечать; пользовательский аудиосервер запущен повторно. Восстанавливаем виртуальные каналы.')
            return True
        except (OSError, subprocess.TimeoutExpired):
            return False


def module_inventory():
    output = pulse('list', 'modules')
    records = re.finditer(
        r'^Module #([0-9]+)\n[ \t]+Name: ([^\n]+)\n[ \t]+Argument: (.*?)\n[ \t]+Usage counter:',
        output, re.MULTILINE | re.DOTALL)
    modules = {int(index): {'index': int(index), 'name': name, 'argument': argument}
               for index, name, argument in (record.groups() for record in records)}
    if output and not modules:
        raise RuntimeError('Не удалось прочитать список pactl list modules: отсутствуют записи Module #ID.')
    return modules


def firefox_binary():
    supplied = os.getenv('NEKTO_FIREFOX', '').strip()
    path = supplied or shutil.which('firefox-esr') or shutil.which('firefox')
    if not path or not Path(path).is_file() or not os.access(path, os.X_OK):
        raise RuntimeError('Firefox не установлен. Запустите bash setup.sh.')
    return str(Path(path).resolve())


class BrowserConfigurationError(RuntimeError):
    pass


def chrome_candidates():
    return (shutil.which('google-chrome'), shutil.which('google-chrome-stable'),
            '/opt/google/chrome/chrome', '/usr/bin/google-chrome', '/usr/bin/google-chrome-stable')


def chrome_binary():
    supplied = os.getenv('NEKTO_CHROME', '').strip()
    if supplied and re.match(r'^(?:[A-Za-z]:[\\/]|\\\\)', supplied):
        supplied = ''
    if supplied:
        if not Path(supplied).is_file() or not os.access(supplied, os.X_OK):
            raise BrowserConfigurationError('NEKTO_CHROME указывает на недоступный Linux-файл. Уберите NEKTO_CHROME из .env для автоматического выбора браузера или задайте полный путь к установленному Chrome.')
        return str(Path(supplied).resolve())
    for path in chrome_candidates():
        if path and Path(path).is_file() and os.access(path, os.X_OK):
            return str(Path(path).resolve())
    try:
        from browser_ipc import runtime_paths
        node, package = runtime_paths()
        result = subprocess.run([str(node), '-e', 'process.stdout.write(require(process.argv[1]).chromium.executablePath())', str(package)],
                                capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            path = result.stdout.strip()
            if path and Path(path).is_file() and os.access(path, os.X_OK):
                return str(Path(path).resolve())
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    raise RuntimeError('Chrome/Chromium не найден. Запустите bash setup.sh: установщик должен установить браузер, затем проверить его доступность.')


def display_available():
    wayland = os.getenv('WAYLAND_DISPLAY', '').strip()
    runtime = os.getenv('XDG_RUNTIME_DIR', '').strip()
    wayland_socket = bool(wayland and (wayland.startswith('/') or runtime)
                          and (Path(runtime) / wayland).is_socket())
    if os.getenv('KAPITOSHKA_OZONE_PLATFORM') == 'wayland' and wayland_socket:
        return wayland_socket
    display = os.getenv('DISPLAY', '').strip()
    if display:
        checker = shutil.which('xdpyinfo')
        if checker:
            try:
                return subprocess.run([checker, '-display', display], stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, timeout=5).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False
        return False
    return wayland_socket


def preflight(*, display=True, browser='chrome', audio=True):
    if audio:
        missing = [name for name in ('pactl', 'pacat', 'parec') if not shutil.which(name)]
        if missing:
            raise RuntimeError('Не установлены ' + ', '.join(missing) + '. Запустите bash setup.sh.')
    if display and not display_available():
        raise RuntimeError('Графический экран недоступен. Запустите бота из открытого терминала RDP/VNC с доступом к рабочему столу. Xvfb создаёт невидимые окна.')
    executable = firefox_binary() if browser == 'firefox' else chrome_binary()
    result = subprocess.run([executable, '--version'], capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError('Браузер найден, но не запускается. Повторите bash setup.sh для установки системных библиотек, затем выполните bash start.sh.')
    pattern, minimum = (r'Firefox\s+(\d+)', 140) if browser == 'firefox' else (r'(?:Google Chrome|Chromium)\s+(\d+)', 120)
    # Also match "Google Chrome for Testing" variant
    pattern_alt = r'(?:Google Chrome for Testing|Chromium)\s+(\d+)'
    output = result.stdout + result.stderr
    version = re.search(pattern, output) or re.search(pattern_alt, output)
    if not version or int(version[1]) < minimum:
        raise RuntimeError(f'Нужен {"Firefox" if browser == "firefox" else "Chrome/Chromium"} {minimum} или новее. Обновите браузер.')
    if audio:
        pulse('info')
    return executable


def firefox_launchers(root, pair, choice_type):
    import shlex
    executable = firefox_binary()
    choices = []
    for number in (pair * 2 + 1, pair * 2 + 2):
        directory = root / '.tools' / f'linux-firefox-{number}'
        directory.mkdir(parents=True, exist_ok=True)
        launcher = directory / 'firefox'
        text = '#!/bin/sh\nexec ' + shlex.quote(executable) + ' "$@"\n'
        if not launcher.is_file() or launcher.read_text(encoding='utf-8') != text:
            launcher.write_text(text, encoding='utf-8', newline='\n')
        launcher.chmod(0o700)
        choices.append(choice_type(f'Приватный Firefox {number}', str(launcher)))
    return tuple(choices)


class LinuxInstanceLock:
    def CloseHandle(self, handle):
        handle.close()


def instance_lock(token, root):
    import fcntl
    runtime = Path(os.getenv('XDG_RUNTIME_DIR') or root / '.tools' / 'linux-locks')
    runtime.mkdir(parents=True, exist_ok=True)
    name = 'nekto-' + hashlib.sha256(token.encode()).hexdigest()[:24] + '.lock'
    descriptor = os.open(runtime / name, os.O_CREAT | os.O_RDWR, 0o600)
    stream = os.fdopen(descriptor, 'w')
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        raise SystemExit('Бот уже запущен. Закройте его старый процесс перед повторным запуском.')
    return LinuxInstanceLock(), stream


class LinuxMixer:
    """Isolated browser outputs and virtual microphones for one voice bot."""
    def __init__(self, root, slot, queue_factory, *, count=2):
        project = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:10]
        self.project = project
        self.prefix = f'kapi_{project}_{os.getpid()}_{slot}'
        self.channels = tuple((f'{self.prefix}_{i}_out', f'KapiToshka_Bot_{slot}_Mic_{i}', i, i)
                              for i in range(1, count + 1))
        self.sources = tuple(f'{self.prefix}_{i}_source' for i in range(1, count + 1))
        self.mic_sinks = tuple(f'{self.prefix}_{i}_mic' for i in range(1, count + 1))
        self.outputs = [queue_factory() for _ in self.channels]
        self.received = deque(maxlen=12 * count)
        self.enabled = [False] * count
        self.error = ''
        self.last_frame = 0.0
        self.audio_ticks = 0
        self.skipped_ticks = 0
        self.max_lateness_ms = 0.0
        self.pending_ticks = 0
        self.capture_frames = [0] * count
        self.capture_pending = [0] * count
        self.capture_peak = [0] * count
        self.playback_peak = [0] * count
        self.playback_dropped = [0] * count
        self.clock_condition = threading.Condition()
        self.capture_times = [0.0] * count
        self.write_times = [0.0] * count
        self.registered = False
        self.modules = []
        self.module_owners = {}
        self.processes = []
        self.threads = []
        self.stopped = threading.Event()
        self.callback = None
        self.callback_lock = threading.RLock()
        self.lock = threading.RLock()
        self.playback = [queue.Queue(maxsize=6) for _ in self.channels]
        self.playback_lock = threading.Lock()
        self.playback_generation = 0
        self.route_inventory = None

    def environment(self, index):
        return dict(os.environ, PULSE_SINK=self.channels[index][0], PULSE_SOURCE=self.sources[index])

    def devices_ready(self):
        sinks = {row['name'] for row in pulse('list', 'sinks', json_output=True)}
        sources = {row['name'] for row in pulse('list', 'sources', json_output=True)}
        return all(row[0] in sinks for row in self.channels) and all(name in sinks for name in self.mic_sinks) and all(name in sources for name in self.sources)

    def _load(self, name, *arguments):
        module = pulse('load-module', name, *arguments)
        if self.route_inventory:
            self.route_inventory.invalidate()
        if not module.isdecimal():
            raise RuntimeError('Аудиосервер не подтвердил создание виртуального канала.')
        self.modules.append(int(module))
        options = dict(value.split('=', 1) for value in arguments if '=' in value)
        self.module_owners[int(module)] = (name, options.get('sink_name') or options.get('source_name'))

    def _devices(self):
        if self.modules and self.devices_ready():
            return
        self._unload()
        self._remove_stale_modules()
        try:
            for index, row in enumerate(self.channels):
                for sink in (row[0], self.mic_sinks[index]):
                    self._load('module-null-sink', f'sink_name={sink}', 'rate=48000',
                               'channels=1', 'channel_map=mono', 'format=s16le',
                               f'sink_properties=device.description={sink}')
                self._load('module-remap-source', f'master={self.mic_sinks[index]}.monitor',
                           f'source_name={self.sources[index]}', 'rate=48000', 'channels=1',
                           'channel_map=mono', 'remix=no',
                           f'source_properties=device.description={row[1]}')
            if not self.devices_ready():
                raise RuntimeError('Не все независимые виртуальные устройства появились в аудиосервере.')
        except BaseException:
            try:
                self._unload()
            except RuntimeError:
                log.warning('Linux: очистка созданных аудиоканалов будет повторена при завершении.')
            raise

    def _unload(self):
        # Only modules created by this object. Physical/default devices are untouched.
        existing = module_inventory() if self.modules else {}
        for number in tuple(reversed(self.modules)):
            row = existing.get(number)
            owner = self.module_owners.get(number)
            try:
                options = dict(value.split('=', 1) for value in shlex.split(row.get('argument', '')) if '=' in value) if row else {}
            except ValueError:
                options = {}
            if row and owner == (row.get('name'), options.get('sink_name') or options.get('source_name')):
                pulse('unload-module', str(number))
                if self.route_inventory:
                    self.route_inventory.invalidate()
            self.modules.remove(number)
            self.module_owners.pop(number, None)

    def _remove_stale_modules(self):
        pattern = re.compile(r'^kapi_' + self.project + r'_([1-9][0-9]*)_([1-9][0-9]*)_([1-5])_(out|mic|source)$')
        removed = 0
        for number, row in sorted(module_inventory().items(), reverse=True):
            try:
                options = dict(value.split('=', 1) for value in shlex.split(row.get('argument', '')) if '=' in value)
            except ValueError:
                continue
            name = options.get('sink_name') or options.get('source_name') or ''
            match = pattern.fullmatch(name)
            if not match or int(match[1]) == os.getpid() or Path('/proc', match[1]).exists():
                continue
            valid_sink = row.get('name') == 'module-null-sink' and match[4] in ('out', 'mic')
            valid_source = (row.get('name') == 'module-remap-source' and match[4] == 'source'
                            and options.get('master') == name.removesuffix('_source') + '_mic.monitor')
            if valid_sink or valid_source:
                pulse('unload-module', str(number))
                removed += 1
        if removed:
            log.info('Linux: удалено оставшихся аудиомодулей завершённых запусков: %s.', removed)

    async def prepare(self):
        def prepare():
            with self.lock:
                self._devices()
        await asyncio.to_thread(prepare)

    async def start(self):
        try:
            await asyncio.to_thread(self._start)
        except BaseException:
            await asyncio.to_thread(self.close)
            raise

    def _start(self):
        with self.lock:
            if self.registered and not self.error and all(p.poll() is None for p in self.processes):
                return
            self.close()
            self._devices()
            self.stopped.clear()
            self.error = ''
            self.capture_times[:] = self.write_times[:] = [time.monotonic()] * len(self.channels)
            with self.clock_condition:
                self.pending_ticks = 0
                self.capture_frames[:] = [0] * len(self.channels)
                self.capture_pending[:] = [0] * len(self.channels)
            self.capture_peak[:] = self.playback_peak[:] = self.playback_dropped[:] = [0] * len(self.channels)
            common = ['--raw', '--format=s16le', '--rate=48000', '--channels=1',
                      '--channel-map=mono', '--latency-msec=60', '--process-time-msec=20',
                      '--client-name=KapiToshka-audio']
            for index, row in enumerate(self.channels):
                capture = subprocess.Popen(['parec', f'--device={row[0]}.monitor', *common],
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                self.processes.append(capture)
                playback = subprocess.Popen(['pacat', f'--device={self.mic_sinks[index]}', *common],
                                            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                self.processes.append(playback)
                for target, arguments in ((self._capture, (index, capture)), (self._write, (index, playback))):
                    thread = threading.Thread(target=target, args=arguments, daemon=True,
                                              name=f'linux-audio-{self.prefix}-{index}-{target.__name__}')
                    self.threads.append(thread)
                    thread.start()
            self.registered = True
            self.last_frame = time.monotonic()
            clock = threading.Thread(target=self._clock, name=f'linux-audio-{self.prefix}-clock', daemon=True)
            self.threads.append(clock)
            clock.start()
            # Startup exits are errors, not a falsely successful connection.
            if self.stopped.wait(.15) or any(p.poll() is not None for p in self.processes):
                raise RuntimeError(self.error or 'Виртуальные потоки PulseAudio/PipeWire не запустились.')

    def _fail(self, message):
        if not self.stopped.is_set():
            self.error = message
            self.registered = False
            self.stopped.set()
            with self.clock_condition:
                self.clock_condition.notify_all()

    def _capture(self, index, process):
        pending = bytearray()
        try:
            while not self.stopped.is_set():
                data = process.stdout.read(SAMPLES * 2)
                if not data:
                    self._fail('PulseAudio/PipeWire отключил приём звука. Переподключите браузеры в /admin.')
                    return
                pending.extend(data)
                self.capture_times[index] = time.monotonic()
                while len(pending) >= len(SILENCE):
                    frame = bytes(pending[:len(SILENCE)])
                    del pending[:len(SILENCE)]
                    if self.enabled[index]:
                        peak = int(np.max(np.abs(np.frombuffer(frame, dtype='<i2').astype(np.int32))))
                        self.capture_peak[index] = max(self.capture_peak[index], peak)
                        self.received.append((index, frame))
                    with self.clock_condition:
                        self.capture_frames[index] += 1
                        self.capture_pending[index] += 1
                        self.pending_ticks = min(self.capture_pending)
                        if self.pending_ticks:
                            self.clock_condition.notify()
        except (OSError, ValueError):
            self._fail('Не удалось получить звук виртуального канала.')

    def _write(self, index, process):
        try:
            while not self.stopped.is_set():
                try:
                    frame = self.playback[index].get(timeout=.1)
                except queue.Empty:
                    continue
                # Unbuffered pipe writes can be short; do not discard PCM tails.
                view = memoryview(frame)
                while view and not self.stopped.is_set():
                    size = process.stdin.write(view)
                    if not size:
                        raise BrokenPipeError
                    view = view[size:]
                self.write_times[index] = time.monotonic()
        except (OSError, ValueError):
            self._fail('Не удалось передать звук в виртуальный микрофон.')

    def discard_call_playback(self):
        with self.playback_lock:
            self.playback_generation += 1
            for pending in self.playback:
                for _ in range(pending.qsize()):
                    try:
                        pending.get_nowait()
                    except queue.Empty:
                        break

    def process_audio(self):
        with self.playback_lock:
            generation = self.playback_generation
        with self.callback_lock:
            if self.callback:
                self.callback()
        for index in range(len(self.channels)):
            samples = self.outputs[index].take(SAMPLES)
            frame = (np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes() if self.enabled[index] else SILENCE
            self.playback_peak[index] = max(self.playback_peak[index], int(np.max(np.abs(samples)) * 32767) if self.enabled[index] else 0)
            target = self.playback[index]
            with self.playback_lock:
                if generation != self.playback_generation:
                    continue
                try:
                    target.put_nowait(frame)
                except queue.Full:
                    try:
                        target.get_nowait()
                        self.playback_dropped[index] += 1
                    except queue.Empty:
                        pass
                    target.put_nowait(frame)
        self.last_frame = time.monotonic()
        self.audio_ticks += 1

    def _clock(self):
        from main import AudioThreadPriority
        with AudioThreadPriority() as priority:
            self.audio_priority = priority.details
            self._clock_loop()

    def _clock_loop(self):
        deadline = None
        earliest_tick = 0
        while not self.stopped.is_set():
            try:
                if any(process.poll() is not None for process in self.processes):
                    self._fail('Один из потоков системного аудиомоста завершился.')
                    return
                if time.monotonic() - min(*self.capture_times, *self.write_times) > 3:
                    self._fail('Аудиосервер перестал передавать данные. Переподключение будет повторено автоматически.')
                    return
                with self.clock_condition:
                    self.clock_condition.wait_for(lambda: self.pending_ticks or self.stopped.is_set(), timeout=.1)
                    if self.stopped.is_set():
                        return
                    if not self.pending_ticks:
                        continue
                    now = time.monotonic()
                    if deadline is None:
                        deadline = now
                    delay = max(deadline, earliest_tick) - now
                    if delay > 0:
                        self.clock_condition.wait(timeout=delay)
                        continue
                    if self.pending_ticks > 6:
                        skipped = self.pending_ticks - 3
                        self.skipped_ticks += skipped
                        self.max_lateness_ms = max(self.max_lateness_ms, (self.pending_ticks - 1) * 20.)
                        self.capture_pending[:] = [value - skipped for value in self.capture_pending]
                        self.pending_ticks = 3
                    self.capture_pending[:] = [value - 1 for value in self.capture_pending]
                    self.pending_ticks -= 1
                self.process_audio()
                # Keep the sample clock phase, but never compress consecutive ticks after a late wakeup.
                earliest_tick = now + .015
                completed = time.monotonic()
                deadline = completed + .02 if completed - deadline > .02 else deadline + .02
            except Exception as exc:
                self._fail(f'Ошибка обработки виртуального звука ({type(exc).__name__}).')
                return

    def set_audio_callback(self, callback):
        with self.callback_lock:
            self.callback = callback
        return True

    def close(self, *, final=False):
        with self.lock:
            self.registered = False
            self.stopped.set()
            with self.clock_condition:
                self.clock_condition.notify_all()
            for process in self.processes:
                if process.poll() is None:
                    process.terminate()
            for process in self.processes:
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1)
                for stream in (process.stdin, process.stdout):
                    if stream:
                        stream.close()
            for thread in self.threads:
                if thread is not threading.current_thread():
                    thread.join(timeout=1)
            self.processes.clear()
            self.threads.clear()
            self.received.clear()
            with self.clock_condition:
                self.pending_ticks = 0
                self.capture_pending[:] = [0] * len(self.channels)
            for output in self.outputs:
                output.clear()
            for pending in self.playback:
                while True:
                    try:
                        pending.get_nowait()
                    except queue.Empty:
                        break
            if final:
                self._unload()


def descendants(pid):
    result = {pid}
    pending = [pid]
    while pending:
        current = pending.pop()
        try:
            tasks = tuple(Path(f'/proc/{current}/task').iterdir())
        except OSError:
            continue
        children = set()
        for task in tasks:
            try:
                children.update((task / 'children').read_text().split())
            except OSError:
                continue
        for value in children:
            child = int(value)
            if child not in result:
                result.add(child)
                pending.append(child)
    return result


class LinuxAudioInventory:
    def __init__(self):
        self.lock = threading.Lock()
        self.rows = None
        self.failure = None
        self.checked_at = 0

    def get(self):
        with self.lock:
            if time.monotonic() - self.checked_at >= .75 or self.rows is None and self.failure is None:
                self.failure = None
                try:
                    self.rows = {name: pulse('list', name, json_output=True)
                                 for name in ('sinks', 'sources', 'sink-inputs', 'source-outputs')}
                except AudioServerUnavailable as error:
                    self.rows = None
                    self.failure = str(error)
                self.checked_at = time.monotonic()
            if self.failure is not None:
                raise AudioServerUnavailable(self.failure)
            return self.rows

    def invalidate(self):
        with self.lock:
            self.rows = None
            self.failure = None


class LinuxAudioRoutes:
    def __init__(self, choices):
        self.choices = choices
        self.channels = ()
        self.mixer = None
        self.processes = {}
        self.state = None
        self.lock = threading.RLock()
        self.inventory = None
        self.shared_inventory = None

    def register(self, choice, process):
        with self.lock:
            self.processes[choice.path] = process
            self.inventory = None

    def browser_ready(self, choice):
        process = self.processes.get(choice.path)
        return process is not None and process.poll() is None

    def _inventory(self):
        if self.shared_inventory:
            return self.shared_inventory.get()
        now = time.monotonic()
        if self.inventory and self.inventory[0] == id(self.mixer) and 0 <= now - self.inventory[1] < .25:
            return self.inventory[2]
        rows = {name: pulse('list', name, json_output=True) for name in ('sinks', 'sources', 'sink-inputs', 'source-outputs')}
        self.inventory = id(self.mixer), time.monotonic(), rows
        return rows

    def _devices_ready(self, rows):
        sinks = {row['name'] for row in rows['sinks']}
        sources = {row['name'] for row in rows['sources']}
        return (self.mixer and all(row[0] in sinks for row in self.channels)
                and all(name in sinks for name in self.mixer.mic_sinks)
                and all(name in sources for name in self.mixer.sources))

    def _streams(self, index, rows):
        process = self.processes.get(self.choices[index].path)
        if process is None or process.poll() is not None:
            raise RuntimeError('Браузер закрыт. Проверка не открывает новые окна.')
        pids = descendants(process.pid)
        def owned(row):
            value = str(row.get('properties', {}).get('application.process.id', ''))
            return value.isdecimal() and int(value) in pids
        return ([row for row in rows['sink-inputs'] if owned(row)],
                [row for row in rows['source-outputs'] if owned(row)])

    def assign(self, indexes=None):
        with self.lock:
            self.inventory = None
            rows = self._inventory()
            if not self._devices_ready(rows):
                raise AudioServerUnavailable('Виртуальные аудиоустройства недоступны. Ожидается восстановление.')
            sinks = {row['name']: row['index'] for row in rows['sinks']}
            sources = {row['name']: row['index'] for row in rows['sources']}
            moved = False
            try:
                for index in range(len(self.choices)) if indexes is None else indexes:
                    playback, recording = self._streams(index, rows)
                    for row in playback:
                        if row['sink'] != sinks[self.channels[index][0]]:
                            moved = True
                            pulse('move-sink-input', str(row['index']), self.channels[index][0])
                    for row in recording:
                        if row['source'] != sources[self.mixer.sources[index]]:
                            moved = True
                            pulse('move-source-output', str(row['index']), self.mixer.sources[index])
            finally:
                self.inventory = None
                if moved and self.shared_inventory:
                    self.shared_inventory.invalidate()

    def is_assigned(self, index, *, require_streams=False):
        with self.lock:
            if not self.mixer:
                return False
            rows = self._inventory()
            if not self._devices_ready(rows):
                return False
            playback, recording = self._streams(index, rows)
            if require_streams and not (playback and recording):
                return False
            sinks = {row['name']: row['index'] for row in rows['sinks']}
            sources = {row['name']: row['index'] for row in rows['sources']}
            return (all(row['sink'] == sinks.get(self.channels[index][0]) for row in playback)
                    and all(row['source'] == sources.get(self.mixer.sources[index]) for row in recording))

    def restore(self):
        # BrowserManager closes owned Firefox first. Never move its live sound to speakers.
        with self.lock:
            if self.mixer:
                self.mixer.close(final=True)
            self.processes.clear()
            self.inventory = None


if __name__ == '__main__':
    import sys
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / '.env')
    if sys.argv[1:] == ['--check-display']:
        raise SystemExit(0 if display_available() else 1)
    if sys.argv[1:] != ['--check-browser']:
        raise SystemExit('Использование: python linux_backend.py --check-browser или --check-display')
    try:
        print('[OK] Браузер найден: ' + chrome_binary())
    except BrowserConfigurationError as exc:
        print('[ERROR] ' + str(exc), file=sys.stderr)
        raise SystemExit(2)
    except RuntimeError as exc:
        print('[ERROR] ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
