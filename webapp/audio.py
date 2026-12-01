"""Browser audio hub: live monitor playback, microphone input and WAV recording."""

from __future__ import annotations

import asyncio
import math
import re
import time
import wave
from array import array
from datetime import datetime
from pathlib import Path

from .bridge import BridgeBase

SAMPLE_RATE = 48_000
FRAME_BYTES = 1_920  # 20 ms of mono 16-bit audio
NAME_RE = re.compile(r'^[A-Za-z0-9_.-]+\.wav$')


def mono_level(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    try:
        samples = array('h')
        samples.frombytes(pcm[:len(pcm) - (len(pcm) % 2)])
        if not samples:
            return 0.0
        if len(samples) > 4096:
            step = max(1, len(samples) // 2048)
            samples = samples[::step]
        total = sum(value * value for value in samples)
        rms = math.sqrt(total / len(samples))
        return min(1.0, rms / 9_000.0)
    except (ValueError, TypeError):
        return 0.0


def to_mono(pcm: bytes) -> bytes:
    """Downmix interleaved stereo to mono, or return mono unchanged."""
    if len(pcm) % 4:
        return pcm
    stereo = array('h')
    stereo.frombytes(pcm[:len(pcm) - (len(pcm) % 4)])
    mono = array('h')
    for index in range(0, len(stereo) - 1, 2):
        mono.append(int((stereo[index] + stereo[index + 1]) / 2))
    return mono.tobytes()


def to_stereo(mono: bytes) -> bytes:
    """Duplicate a mono 16-bit stream into interleaved stereo."""
    if len(mono) % 2:
        mono = mono[:-1]
    out = bytearray(len(mono) * 2)
    out[0::4] = mono[0::2]
    out[1::4] = mono[1::2]
    out[2::4] = mono[0::2]
    out[3::4] = mono[1::2]
    return bytes(out)


class AudioClient:
    def __init__(self, ws, user_id: int):
        self.ws = ws
        self.user_id = user_id
        self.monitor = True
        self.microphone = True
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
        self.sender = asyncio.create_task(self._send_loop(), name=f'audio-send-{user_id}')
        self.dropped = 0

    async def _send_loop(self) -> None:
        try:
            while True:
                data = await self.queue.get()
                await self.ws.send_bytes(data)
        except (asyncio.CancelledError, ConnectionError, RuntimeError):
            pass

    def enqueue(self, data: bytes) -> None:
        if not self.monitor:
            return
        try:
            self.queue.put_nowait(data)
        except asyncio.QueueFull:
            self.dropped += 1
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self.queue.put_nowait(data)
            except asyncio.QueueFull:
                pass

    async def close(self) -> None:
        self.sender.cancel()
        await asyncio.gather(self.sender, return_exceptions=True)


class WebRecorder:
    def __init__(self, directory: Path, label: str = 'web'):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.started = time.time()
        stamp = datetime.fromtimestamp(self.started).strftime('%Y-%m-%d_%H-%M-%S')
        self.name = f'{label}_{stamp}.wav'
        self.path = self.directory / self.name
        self.wave = wave.open(str(self.path), 'wb')
        self.wave.setnchannels(1)
        self.wave.setsampwidth(2)
        self.wave.setframerate(SAMPLE_RATE)
        self.samples = 0
        self.error = ''
        self._closed = False

    @property
    def active(self) -> bool:
        return not self._closed

    def feed(self, pcm: bytes) -> None:
        if not pcm:
            return
        if len(pcm) % 2:
            pcm = pcm[:-1]
        try:
            self.wave.writeframesraw(pcm)
            self.samples += len(pcm) // 2
        except (OSError, ValueError) as exc:
            self.error = str(exc) or type(exc).__name__

    def stop(self) -> dict:
        try:
            self.wave.close()
        except (OSError, ValueError):
            pass
        self._closed = True
        duration = self.samples / SAMPLE_RATE
        return {
            'name': self.name,
            'bytes': self.path.stat().st_size if self.path.exists() else 0,
            'duration': round(duration, 2),
            'created_at': self.started,
            'error': self.error,
        }


class AudioHub:
    def __init__(self, bridge: BridgeBase, recordings_dir: Path):
        self.bridge = bridge
        self.recordings_dir = Path(recordings_dir)
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.clients: set[AudioClient] = set()
        self.monitor_level = 0.0
        self.mic_level = 0.0
        self.recorder: WebRecorder | None = None
        self.last_recording: dict | None = None
        self._task: asyncio.Task | None = None
        self._running = False
        self._cleanup_task: asyncio.Task | None = None
        # Recordings older than this many seconds will be auto-deleted (1 day = 86400 seconds)
        self.max_recording_age = 86400

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name='web-audio-hub')
        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name='web-audio-cleanup')

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._cleanup_task:
            self._cleanup_task.cancel()
            await asyncio.gather(self._cleanup_task, return_exceptions=True)
            self._cleanup_task = None
        for client in list(self.clients):
            await self.unregister(client)
        if self.recorder:
            self.stop_recording()

    async def _loop(self) -> None:
        while self._running:
            started = time.monotonic()
            try:
                pcm = self.bridge.read_monitor()
            except Exception:
                pcm = None
            if pcm:
                mono = to_mono(pcm) if getattr(self.bridge, 'monitor_stereo', True) else pcm
                level = mono_level(mono)
                self.monitor_level = max(level, self.monitor_level * 0.72)
                if self.recorder:
                    self.recorder.feed(mono)
                if self.clients and self.bridge.monitor:
                    for client in tuple(self.clients):
                        client.enqueue(mono)
            else:
                self.monitor_level *= 0.8
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(0.0, 0.02 - elapsed))

    async def register(self, ws, user_id: int) -> AudioClient:
        client = AudioClient(ws, user_id)
        self.clients.add(client)
        return client

    async def unregister(self, client: AudioClient) -> None:
        self.clients.discard(client)
        await client.close()

    def feed_mic(self, user_id: int, data: bytes) -> bool:
        if not data or len(data) > 19_200 or len(data) % 2:
            return False
        mono = data
        self.mic_level = max(mono_level(mono), self.mic_level * 0.72)
        if not self.bridge.microphone or not self.bridge.running:
            return False
        self.bridge.feed_mic(user_id, to_stereo(mono))
        return True

    def start_recording(self, label: str = 'web') -> dict:
        if self.recorder:
            raise ValueError('Запись уже идёт.')
        self.recorder = WebRecorder(self.recordings_dir, label=label)
        return {
            'name': self.recorder.name,
            'started_at': self.recorder.started,
            'active': True,
        }

    def stop_recording(self) -> dict:
        if not self.recorder:
            raise ValueError('Запись не запущена.')
        recorder, self.recorder = self.recorder, None
        info = recorder.stop()
        self.last_recording = info
        return info

    def recording_state(self) -> dict:
        if self.recorder:
            return {
                'active': True,
                'name': self.recorder.name,
                'started_at': self.recorder.started,
                'duration': round((time.time() - self.recorder.started), 2),
            }
        return {'active': False, 'name': None, 'started_at': None, 'duration': 0}

    def list_recordings(self) -> list[dict]:
        items = []
        for path in sorted(self.recordings_dir.glob('*.wav'), key=lambda item: item.stat().st_mtime, reverse=True):
            try:
                stat = path.stat()
                duration = 0.0
                try:
                    with wave.open(str(path), 'rb') as handle:
                        frames = handle.getnframes()
                        rate = handle.getframerate() or SAMPLE_RATE
                        duration = frames / rate
                except (OSError, wave.Error, EOFError):
                    pass
                items.append({
                    'name': path.name,
                    'bytes': stat.st_size,
                    'created_at': stat.st_mtime,
                    'duration': round(duration, 2),
                })
            except OSError:
                continue
        return items

    def recording_path(self, name: str) -> Path:
        if not NAME_RE.fullmatch(name or ''):
            raise ValueError('Некорректное имя файла.')
        path = (self.recordings_dir / name).resolve()
        if path.parent != self.recordings_dir.resolve() or not path.is_file():
            raise ValueError('Запись не найдена.')
        return path

    def delete_recording(self, name: str) -> None:
        path = self.recording_path(name)
        path.unlink()

    async def _cleanup_loop(self) -> None:
        """Background task to delete recordings older than max_recording_age."""
        while self._running:
            try:
                await self._cleanup_old_recordings()
            except Exception as exc:
                # Log but don't crash the cleanup loop
                import logging
                logging.getLogger(__name__).error('Recording cleanup error: %s', exc)
            # Check every hour
            await asyncio.sleep(3600)

    async def _cleanup_old_recordings(self) -> None:
        """Delete recording files older than max_recording_age."""
        now = time.time()
        deleted = 0
        for path in self.recordings_dir.glob('*.wav'):
            try:
                stat = path.stat()
                if now - stat.st_mtime > self.max_recording_age:
                    path.unlink()
                    deleted += 1
            except OSError:
                continue
        if deleted:
            import logging
            logging.getLogger(__name__).info('Auto-deleted %d old recording(s)', deleted)
