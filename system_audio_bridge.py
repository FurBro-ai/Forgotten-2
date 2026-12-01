import asyncio
from collections import deque
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import numpy as np


RATE = 48000
FRAMES = 960


class ProjectAudioBridge:
    def __init__(self, journal, *, filter_notifications=True):
        import main
        self.journal = journal
        self.router = main.AudioRouter(jitter_frames=2 if main.IS_LINUX else 0, discord_jitter_frames=2)
        self.legs = [SimpleNamespace(enabled=True), SimpleNamespace(enabled=True)]
        self.running = self.audio_ready = False
        self.error = ''
        self.site_controls = False
        self.page_audio = False
        self.requires_audio_route = False
        self.routed = [False, False]
        self._call_audio_active = (True, True)
        self.task = None
        self.main = main
        self.notification_filters = [main.NotificationFilter.load() for _ in range(2)] if filter_notifications else [None,None]
        if main.IS_LINUX:
            from linux_backend import LinuxMixer
            self.mixer = LinuxMixer(main.ROOT, 1, main.SampleQueue)
        else:
            import os
            directory = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'VB'
            self.mixer = main.MatrixMixer(count=2) if (directory/'VBAudioMatrix'/'VBAudioMatrixCoconut_x64.exe').is_file() else main.SystemMixer()

    def filter_remote(self, index, pcm):
        return filter_audio(self,index,pcm)

    def _audio_tick(self):
        self.main.BridgeManager._audio_tick(self)

    async def start(self):
        if self.running:
            return
        try:
            await self.mixer.start()
            self.mixer.enabled[:] = [True, True]
            self.running = self.audio_ready = True
            self.task = asyncio.create_task(self.main.BridgeManager._pump(self))
            self.journal.emit('audio.started', backend='project', channels=[list(item[:2]) for item in self.mixer.channels])
            print('Виртуальные выходы браузеров / микрофоны:', flush=True)
            for index, channel in enumerate(self.mixer.channels):
                print(f'{index+1}: {channel[0]} / {channel[1]}', flush=True)
        except BaseException:
            await self.stop()
            raise

    async def stop(self):
        self.running = self.audio_ready = False
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        await asyncio.to_thread(self.mixer.close)
        for sound_filter in self.notification_filters:
            if sound_filter:
                sound_filter.reset()
        self.journal.emit('audio.stopped', backend='project')

    def feed_discord(self, user_id, pcm):
        self.router.feed_discord(user_id, pcm)

    def read_monitor(self):
        return self.router.read_monitor()

    def health(self):
        task_error = None
        if self.task and self.task.done() and not self.task.cancelled():
            exc = self.task.exception()
            if exc:
                task_error = type(exc).__name__
        self.error = self.mixer.error or task_error or ''
        return {'running': self.running, 'error': self.error, 'backend': 'project',
                'notification_filter': filter_health(self),
                'input_stalled': self.audio_ready and time.monotonic()-self.mixer.last_frame > 2,
                'ticks': getattr(self.mixer, 'audio_ticks', None),
                'pending_ticks': getattr(self.mixer, 'pending_ticks', None),
                'packet_gaps': getattr(self.mixer, 'packet_gaps', None),
                'buffered_chunks': len(self.mixer.received)}


def list_devices(sd=None):
    if sd is None:
        import sounddevice as sd
    hosts = sd.query_hostapis()
    return [{'index': index, 'name': device['name'], 'hostapi': hosts[device['hostapi']]['name'],
             'inputs': device['max_input_channels'], 'outputs': device['max_output_channels']}
            for index, device in enumerate(sd.query_devices())]


def resolve_device(spec, direction, sd):
    devices = list_devices(sd)
    if not isinstance(spec, dict) or not isinstance(spec.get('name'), str) or not isinstance(spec.get('hostapi'), str):
        raise ValueError('Аудиоустройство задаётся точным name и hostapi из --list-devices.')
    matches = [item for item in devices if item['name'] == spec['name'] and item['hostapi'] == spec['hostapi']
               and item[direction] > 0]
    if len(matches) != 1:
        raise ValueError(f'Устройство не найдено однозначно: {spec["name"]} / {spec["hostapi"]}.')
    return matches[0]


def filter_health(bridge):
    return [dict(available=value is not None,detected=value.detected if value else 0,
                 buffered_samples=len(value.pending) if value else 0,
                 lookahead_ms=(len(value.prefix)+value.LOOKAHEAD)/48 if value else 0) for value in bridge.notification_filters]


def filter_audio(bridge,index,pcm):
    sound_filter = bridge.notification_filters[index]
    if not sound_filter:
        return pcm
    try:
        return sound_filter.process(pcm)
    except Exception as exc:
        bridge.notification_filters[index] = None
        bridge.journal.emit('audio.filter_error',channel=index+1,error_type=type(exc).__name__,original_audio_retained=True)
        return pcm


class SystemAudioBridge:
    def __init__(self, config, journal, router=None, sd=None):
        if not isinstance(config,dict):
            raise ValueError('Нужна конфигурация аудиомоста.')
        if sd is None:
            import sounddevice as sd
        if router is None:
            from main import AudioRouter
            router = AudioRouter()
        self.sd, self.router, self.journal = sd, router, journal
        from main import NotificationFilter
        self.notification_filters = [NotificationFilter.load() for _ in range(2)] if config.get('filter_notifications',True) else [None,None]
        if not isinstance(config, dict) or len(config.get('legs', [])) != 2:
            raise ValueError('В аудиоконфигурации нужны два legs с capture и playback.')
        self.devices = [(resolve_device(leg['capture'], 'inputs', sd),
                         resolve_device(leg['playback'], 'outputs', sd)) for leg in config['legs']]
        if len({item['index'] for pair in self.devices for item in pair}) != 4:
            raise ValueError('Требуются четыре разных устройства: два выхода браузеров и два виртуальных микрофона.')
        if config.get('confirm_virtual_devices') is not True:
            raise ValueError('Подтвердите confirm_virtual_devices: true после выбора только виртуальных каналов.')
        self.lock = threading.Lock()
        self.inputs = [deque(maxlen=6), deque(maxlen=6)]
        self.outputs = [deque(maxlen=6), deque(maxlen=6)]
        self.signal = threading.Event()
        self.stopped = threading.Event()
        self.streams = []
        self.worker = None
        self.running = False
        self.counters = {'input_dropped': [0, 0], 'output_dropped': [0, 0],
                         'input_status': [0, 0], 'output_status': [0, 0],
                         'output_empty': [0, 0], 'ticks': 0}
        self.last_input = [0, 0]
        self.rms = [0.0, 0.0]
        self.latencies = []
        self.error = ''

    @classmethod
    def from_file(cls, path, journal, **kwargs):
        return cls(json.loads(Path(path).read_text(encoding='utf-8')), journal, **kwargs)

    def input_callback(self, index, data, frames, timing, status):
        if self.stopped.is_set():
            return
        if frames != FRAMES:
            self.error = 'Аудиоустройство не поддержало блок 960 отсчётов.'
            self.stopped.set()
            self.signal.set()
            return
        now = time.monotonic()
        with self.lock:
            if len(self.inputs[index]) == self.inputs[index].maxlen:
                self.counters['input_dropped'][index] += 1
            self.inputs[index].append((now, data.copy()))
            self.last_input[index] = now
            if status:
                self.counters['input_status'][index] += 1
        if index == 0:
            self.signal.set()

    def output_callback(self, index, data, frames, timing, status):
        data.fill(0)
        if self.stopped.is_set():
            return
        if frames != FRAMES:
            self.error = 'Аудиоустройство не поддержало блок 960 отсчётов.'
            self.stopped.set()
            self.signal.set()
            return
        with self.lock:
            if status:
                self.counters['output_status'][index] += 1
            frame = self.outputs[index].popleft() if self.outputs[index] else None
            if frame is None:
                self.counters['output_empty'][index] += 1
        if frame is not None:
            data[:] = np.frombuffer(frame, dtype='<i2').astype(np.float32)[:, None] / 32768

    def _run(self):
        from main import AudioThreadPriority
        with AudioThreadPriority():
            self._run_audio()

    def _run_audio(self):
        try:
            while not self.stopped.is_set():
                if not self.signal.wait(.1):
                    continue
                self.signal.clear()
                while not self.stopped.is_set():
                    skipped = [0,0]
                    with self.lock:
                        if not self.inputs[0]:
                            break
                        while len(self.inputs[0]) > 2:
                            self.inputs[0].popleft()
                            skipped[0] += FRAMES
                            self.counters['input_dropped'][0] += 1
                        first = self.inputs[0].popleft()
                        while len(self.inputs[1]) > 2:
                            self.inputs[1].popleft()
                            skipped[1] += FRAMES
                            self.counters['input_dropped'][1] += 1
                        second = self.inputs[1].popleft() if self.inputs[1] else None
                    for index, item in enumerate((first, second)):
                        if skipped[index] and self.notification_filters[index]:
                            self.notification_filters[index].discard(skipped[index])
                            self.router.clear(index)
                        if item is None:
                            continue
                        stamp, data = item
                        if time.monotonic() - stamp > .12:
                            self.router.clear(index)
                            if self.notification_filters[index]:
                                self.notification_filters[index].discard(FRAMES)
                            continue
                        mono = np.nan_to_num(data.astype(np.float32).mean(axis=1), nan=0, posinf=0, neginf=0)
                        self.rms[index] = float(np.sqrt(np.mean(mono * mono)))
                        pcm = (np.clip(mono, -1, 1) * 32767).astype('<i2').tobytes()
                        self.router.feed_remote(index, filter_audio(self,index,pcm))
                    outgoing = self.router.tick()
                    with self.lock:
                        for index, frame in enumerate(outgoing):
                            if len(self.outputs[index]) == self.outputs[index].maxlen:
                                self.counters['output_dropped'][index] += 1
                            self.outputs[index].append(frame)
                        self.counters['ticks'] += 1
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            self.journal.exception('audio.worker_error', exc)
            self.stopped.set()

    def start(self):
        if self.running:
            return
        if self.worker is not None:
            raise RuntimeError('Создайте новый аудиомост после его остановки.')
        for capture, playback in self.devices:
            self.sd.check_input_settings(device=capture['index'], channels=min(2, capture['inputs']), dtype='float32', samplerate=RATE)
            self.sd.check_output_settings(device=playback['index'], channels=min(2, playback['outputs']), dtype='float32', samplerate=RATE)
        try:
            for index, (capture, playback) in enumerate(self.devices):
                output = self.sd.OutputStream(device=playback['index'], channels=min(2, playback['outputs']),
                                              dtype='float32', samplerate=RATE, blocksize=FRAMES, latency=.06,
                                              callback=lambda *args, i=index: self.output_callback(i, *args))
                self.streams.append(output)
                incoming = self.sd.InputStream(device=capture['index'], channels=min(2, capture['inputs']),
                                               dtype='float32', samplerate=RATE, blocksize=FRAMES, latency=.06,
                                               callback=lambda *args, i=index: self.input_callback(i, *args))
                self.streams.append(incoming)
            self.worker = threading.Thread(target=self._run, name='system-audio-bridge', daemon=True)
            self.worker.start()
            for stream in self.streams:
                stream.start()
                self.latencies.append(stream.latency)
            self.running = True
            self.journal.emit('audio.started', rate=RATE, block_frames=FRAMES, latencies=self.latencies,
                              devices=[[device['name'] for device in pair] for pair in self.devices])
        except BaseException:
            self.stop()
            raise

    def feed_discord(self, user_id, pcm):
        self.router.feed_discord(user_id, pcm)

    def read_monitor(self):
        return self.router.read_monitor()

    def health(self):
        now = time.monotonic()
        with self.lock:
            counters = {key: list(value) if isinstance(value, list) else value for key, value in self.counters.items()}
            return {'running': self.running and not self.stopped.is_set(), 'error': self.error,
                    'notification_filter':filter_health(self),
                    'input_stalled': [now - stamp > 2 for stamp in self.last_input],
                    'rms': list(self.rms), 'input_queue': [len(item) for item in self.inputs],
                    'output_queue': [len(item) for item in self.outputs], **counters}

    def stop(self):
        self.running = False
        self.stopped.set()
        self.signal.set()
        for stream in reversed(self.streams):
            try:
                stream.abort()
            except Exception as exc:
                self.journal.exception('audio.stop_error', exc)
            try:
                stream.close()
            except Exception as exc:
                self.journal.exception('audio.close_error', exc)
        self.streams.clear()
        if self.worker and self.worker is not threading.current_thread():
            self.worker.join(timeout=3)
            if self.worker.is_alive():
                self.journal.emit('audio.worker_shutdown_timeout')
        self.journal.emit('audio.stopped', **self.health())


def configure(path, sd=None):
    devices = list_devices(sd)
    print(json.dumps(devices, ensure_ascii=False, indent=2))
    legs = []
    for number in (1, 2):
        pair = {}
        for key, direction, label in (('capture', 'inputs', 'захват выхода браузера'),
                                      ('playback', 'outputs', 'выход в виртуальный микрофон')):
            index = int(input(f'Собеседник {number}, {label}: индекс устройства: '))
            selected = next((device for device in devices if device['index'] == index and device[direction] > 0), None)
            if selected is None:
                raise ValueError('Неверное устройство или направление.')
            pair[key] = {key: selected[key] for key in ('name', 'hostapi')}
        legs.append(pair)
    if input('Выбраны только отдельные виртуальные каналы, без микрофона/динамиков ПК? Введите ДА: ').strip().upper() != 'ДА':
        raise ValueError('Конфигурация не сохранена.')
    config = {'legs': legs, 'confirm_virtual_devices': True}
    Path(path).write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
    return config
