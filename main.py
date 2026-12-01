from __future__ import annotations
from collections import deque
import threading
import time
import os
for _thread_variable in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS'):
    os.environ[_thread_variable] = '1'
import numpy as np
import aiohttp
from importlib.metadata import version
import davey
import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
import re
import inspect
import logging
import random
from typing import Any
import sys
if __name__ == '__main__':
    sys.modules.setdefault('main', sys.modules[__name__])
from dotenv import load_dotenv
from browser_proxy import browser_proxy, configure_firefox
try:
    from proxy_manager import create_proxy_manager_from_env
except Exception:
    create_proxy_manager_from_env = None
from browser_ipc import IPCPage, WorkerCommandError, unpacked_extension_dirs
import json
import ctypes
import hashlib
import subprocess
import struct
import queue
import math
from datetime import datetime, timezone, timedelta
from session_diagnostics import SessionJournal, DiagnosticLogHandler, DiagnosticCaptureFilter, watch_runtime, safe_url, event_id
from project_info import NAME as PROJECT_NAME, URL as PROJECT_URL, ISSUES_URL as PROJECT_ISSUES_URL, DESCRIPTION as PROJECT_DESCRIPTION, FOOTER as PROJECT_FOOTER
SAMPLES = 960
SILENCE = bytes(SAMPLES * 2)
SILENCE_NP = np.zeros(SAMPLES, dtype=np.int16).tobytes()
_MIX_BUFFER = np.zeros(SAMPLES, dtype=np.float32)
IS_LINUX = sys.platform.startswith('linux')
session_journal = None

# Lazy Discord import - only load when actually needed (not in webapp mode)
_NO_DISCORD = os.getenv('NEKTO_NO_DISCORD', '').strip().lower() in ('1', 'true', 'yes', 'on') \
    or os.getenv('WEB_MODE', '').strip().lower() in ('demo', 'real', 'auto')

if not _NO_DISCORD:
    import discord
    from importlib.metadata import version
    import davey
    from discord.ext.voice_recv.opus import PacketDecoder
    from discord.ext import commands
    from discord.ext import voice_recv
else:
    # Minimal stubs for webapp mode - only what's needed at module level
    import types
    
    # Create a module to hold stubs
    discord = types.ModuleType('discord')
    discord.opus = types.ModuleType('discord.opus')
    discord.ext = types.ModuleType('discord.ext')
    discord.ext.voice_recv = types.ModuleType('discord.ext.voice_recv')
    discord.ext.commands = types.ModuleType('discord.ext.commands')
    discord.voice_state = types.ModuleType('discord.voice_state')
    discord.player = types.ModuleType('discord.player')
    discord.enums = types.ModuleType('discord.enums')
    discord.ui = types.ModuleType('discord.ui')
    discord.utils = types.ModuleType('discord.utils')
    
    # Opus encoder stub
    class _OpusEncoderStub:
        CHANNELS = 1
        SAMPLE_SIZE = 2
        FRAME_SIZE = 1920
        SAMPLES_PER_FRAME = 960
        @staticmethod
        def _lib():
            return None
    discord.opus.Encoder = _OpusEncoderStub
    
    # AudioSource stub
    class _AudioSourceStub:
        pass
    discord.AudioSource = _AudioSourceStub
    
    # VoiceConnectionState stub
    class _VoiceConnectionStateStub:
        pass
    discord.voice_state.VoiceConnectionState = _VoiceConnectionStateStub
    
    # Player stub
    class _PlayerStub:
        OPUS_SILENCE = b''
    discord.player = _PlayerStub
    
    # Enums stub
    class _SpeakingState:
        voice = 1
        none = 0
    class _SpeakingStateEnum:
        voice = _SpeakingState.voice
        none = _SpeakingState.none
    discord.enums.SpeakingState = _SpeakingStateEnum
    
    # Intents stub
    class _IntentsStub:
        @staticmethod
        def default():
            return None
    discord.Intents = _IntentsStub
    
    # Basic class stubs
    for name in ('Client', 'VoiceClient', 'VoiceChannel', 'VoiceState', 'Member', 'User', 
                 'Guild', 'Interaction', 'Thread', 'TextDisplay', 'ChannelSelect', 
                 'RoleSelect', 'ButtonStyle', 'ChannelType', 'AllowedMentions',
                 'HTTPException', 'NotFound', 'Forbidden', 'InteractionResponded'):
        setattr(discord, name, type(name, (), {}))
    
    # Embed
    class _EmbedStub:
        def __init__(self, *args, **kwargs):
            pass
    discord.Embed = _EmbedStub
    
    # AllowedMentions
    class _AllowedMentionsStub:
        @staticmethod
        def none():
            return None
    discord.AllowedMentions = _AllowedMentionsStub
    
    # utils
    class _UtilsStub:
        @staticmethod
        def escape_markdown(text):
            return text
    discord.utils = _UtilsStub
    
    # ui module
    ui_module = types.ModuleType('discord.ui')
    class _ViewStub:
        pass
    class _ButtonStub:
        pass
    class _SelectStub:
        pass
    class _ChannelSelectStub:
        pass
    class _RoleSelectStub:
        pass
    class _ChannelSelectStub2:
        pass
    class _RoleSelectStub2:
        pass
    class _ButtonStyleStub:
        primary = 1
        secondary = 2
        success = 3
        danger = 4
    class _ActionRowStub:
        pass
    class _LayoutViewStub:
        pass
    class _TextDisplayStub:
        def __init__(self, *args, **kwargs):
            pass
    # Decorators
    def _select_decorator(*args, **kwargs):
        def wrapper(func):
            return func
        return wrapper
    def _button_decorator(*args, **kwargs):
        def wrapper(func):
            return func
        return wrapper
    ui_module.View = _ViewStub
    ui_module.Button = _ButtonStub
    ui_module.Select = _SelectStub
    ui_module.ChannelSelect = _ChannelSelectStub
    ui_module.RoleSelect = _RoleSelectStub
    ui_module.ChannelSelect = _ChannelSelectStub2
    ui_module.RoleSelect = _RoleSelectStub2
    ui_module.ButtonStyle = _ButtonStyleStub
    ui_module.ActionRow = _ActionRowStub
    ui_module.LayoutView = _LayoutViewStub
    ui_module.TextDisplay = _TextDisplayStub
    ui_module.select = _select_decorator
    ui_module.button = _button_decorator
    discord.ui = ui_module
    discord.ButtonStyle = _ButtonStyleStub
    
    # ChannelType
    class _ChannelTypeStub:
        voice = 2
        text = 0
    discord.ChannelType = _ChannelTypeStub
    
    # Exceptions
    for name in ('HTTPException', 'NotFound', 'Forbidden', 'InteractionResponded'):
        setattr(discord, name, type(name, (Exception,), {}))
    
    # VoiceClient stub
    class _VoiceClientStub:
        pass
    discord.VoiceClient = _VoiceClientStub
    discord.VoiceChannel = type('VoiceChannel', (), {})
    discord.VoiceState = type('VoiceState', (), {})
    discord.Member = type('Member', (), {})
    discord.User = type('User', (), {})
    discord.Guild = type('Guild', (), {})
    discord.Interaction = type('Interaction', (), {})
    discord.Client = type('Client', (), {})
    
    # Embed color
    class _ColorStub:
        def __init__(self, value):
            self.value = value
    discord.Color = _ColorStub
    
    # utils.escape_markdown
    discord.utils.escape_markdown = staticmethod(lambda text: text)
    
    # PacketDecoder, commands, voice_recv
    PacketDecoder = None
    commands = None
    voice_recv = None
    davey = None
    
    # Stub for VoiceRecvClient used in type annotations and isinstance checks
    class _VoiceRecvClientStub:
        pass
    class _VoiceRecvModuleStub:
        VoiceRecvClient = type('_VoiceRecvClientStub', (), {})
        AudioSink = type('_AudioSinkStub', (), {})
        @staticmethod
        def listen():
            pass
        @staticmethod
        def stop_listening():
            pass
    voice_recv = _VoiceRecvModuleStub()
    
    # Stub for commands.Bot
    class _CommandsBotStub:
        def __init__(self, *args, **kwargs):
            pass
        def add_listener(self, *args, **kwargs):
            pass
        def remove_listener(self, *args, **kwargs):
            pass
    class _CommandsModuleStub:
        Bot = _CommandsBotStub
    commands = _CommandsModuleStub()


def diagnostic_event(event, **fields):
    if session_journal is not None:
        session_journal.emit(event, **fields)


def diagnostic_error(event, exc, **fields):
    if session_journal is not None:
        session_journal.exception(event, exc, **fields)

def configure_audio_priority():
    try:
        if IS_LINUX:
            current = os.getpriority(os.PRIO_PROCESS, 0)
            os.setpriority(os.PRIO_PROCESS, 0, min(current, -10))
            print(f'[OK] Python: приоритет аудиомоста nice={os.getpriority(os.PRIO_PROCESS, 0)}.', flush=True)
        elif os.name == 'nt':
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            if not kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x80):
                raise ctypes.WinError(ctypes.get_last_error())
            print('[OK] Python: высокий приоритет аудиомоста.', flush=True)
    except OSError:
        print('[WARNING] Повысить приоритет Python не удалось; продолжаем с текущим приоритетом.', flush=True)


class AudioThreadPriority:
    def __init__(self):
        self.handle = None
        self.previous = None
        self.details = {'enabled': False}

    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            return self
        try:
            if IS_LINUX:
                self.tid = threading.get_native_id()
                self.previous = os.getpriority(os.PRIO_PROCESS, self.tid)
                os.setpriority(os.PRIO_PROCESS, self.tid, min(self.previous, -12))
                self.details = dict(enabled=True, backend='nice', value=os.getpriority(os.PRIO_PROCESS, self.tid))
            elif os.name == 'nt':
                self.avrt = ctypes.WinDLL('avrt', use_last_error=True)
                self.avrt.AvSetMmThreadCharacteristicsW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
                self.avrt.AvSetMmThreadCharacteristicsW.restype = ctypes.c_void_p
                self.avrt.AvSetMmThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
                self.avrt.AvSetMmThreadPriority.restype = ctypes.c_int
                self.avrt.AvRevertMmThreadCharacteristics.argtypes = [ctypes.c_void_p]
                self.avrt.AvRevertMmThreadCharacteristics.restype = ctypes.c_int
                task = ctypes.c_uint32()
                self.handle = self.avrt.AvSetMmThreadCharacteristicsW('Audio', ctypes.byref(task))
                if not self.handle or not self.avrt.AvSetMmThreadPriority(self.handle, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
                self.details = dict(enabled=True, backend='MMCSS', task='Audio', priority='high')
        except (OSError, AttributeError) as exc:
            if self.handle:
                try:
                    self.avrt.AvRevertMmThreadCharacteristics(self.handle)
                except OSError:
                    pass
                self.handle = None
            self.details = dict(enabled=False, reason=type(exc).__name__)
        diagnostic_event('audio.thread_priority', thread=threading.current_thread().name, **self.details)
        return self

    def __exit__(self, *args):
        try:
            if self.handle:
                self.avrt.AvRevertMmThreadCharacteristics(self.handle)
            if self.previous is not None:
                os.setpriority(os.PRIO_PROCESS, self.tid, self.previous)
        except OSError as exc:
            diagnostic_error('audio.priority_restore_error', exc)

def mix(*frames: bytes, gain: float=0.7) -> bytes:
    """Ultra-low latency mixing using pre-allocated buffer."""
    valid = []
    for f in frames:
        if len(f) == SAMPLES * 2:
            valid.append(np.frombuffer(f, dtype=np.int16))
    if not valid:
        return SILENCE_NP
    
    # Use pre-allocated buffer to avoid allocation
    np.copyto(_MIX_BUFFER, valid[0].astype(np.float32))
    for arr in valid[1:]:
        _MIX_BUFFER[:] += arr.astype(np.float32)
    _MIX_BUFFER[:] *= gain
    
    # In-place clipping and conversion
    np.clip(_MIX_BUFFER, -32768, 32767, out=_MIX_BUFFER)
    return _MIX_BUFFER.astype(np.int16).tobytes()

class FrameBuffer:
    __slots__ = ('prefill', 'started', 'frames', 'pending', 'starved', '_maxlen')

    def __init__(self, prefill=0):
        self.prefill = prefill
        self.started = not prefill
        self._maxlen = 6 + prefill
        self.frames = deque(maxlen=self._maxlen)
        self.pending = bytearray()
        self.starved = False

    def put(self, pcm: bytes):
        # Fast path: avoid bytearray if possible
        self.pending.extend(pcm)
        pending_len = len(self.pending)
        frame_size = SAMPLES * 2
        while pending_len >= frame_size:
            self.frames.append(self.pending[:frame_size])
            del self.pending[:frame_size]
            pending_len -= frame_size

    def pop(self):
        if not self.started:
            if len(self.frames) <= self.prefill:
                return SILENCE
            self.started = True
        if not self.prefill and len(self.frames) > 4:
            # Keep only latest 3 frames to minimize latency
            while len(self.frames) > 3 + self.prefill:
                self.frames.popleft()
        if self.frames:
            return self.frames.popleft()
        self.starved = True
        self.started = not self.prefill
        return SILENCE


class MonoOpusEncoder(discord.opus.Encoder):
    CHANNELS = 1
    SAMPLE_SIZE = 2
    FRAME_SIZE = SAMPLES * 2


class ConversationRecording:
    def __init__(self, slot, directory=None):
        self.slot = slot
        self.directory = Path(directory) if directory is not None else ROOT / 'recordings'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.started = datetime.now(timezone(timedelta(hours=3)))
        self.path = self.directory / f'bot-{slot}_{self.started:%Y-%m-%d_%H-%M-%S_%f}.opus'
        # Ultra-low latency: 64kbps + FEC + VOICE mode + DTX off + lowest complexity
        self.encoder = MonoOpusEncoder(bitrate=64, fec=True, signal_type='voice')
        delay = ctypes.c_int()
        result = discord.opus._lib.opus_encoder_ctl(self.encoder._state, 4027, ctypes.byref(delay))
        if result != 0:
            raise RuntimeError('Не удалось определить задержку аудиокодека.')
        self.pre_skip = delay.value
        # Additional Opus encoder optimizations for minimum latency
        try:
            opus_lib = discord.opus._lib
            # Disable DTX (Discontinuous Transmission) - adds latency
            opus_lib.opus_encoder_ctl(self.encoder._state, 4029, 0)  # OPUS_SET_DTX(0)
            # Set complexity to 0 (fastest encoding)
            opus_lib.opus_encoder_ctl(self.encoder._state, 4011, 0)  # OPUS_SET_COMPLEXITY(0)
            # Set max bandwidth to fullband
            opus_lib.opus_encoder_ctl(self.encoder._state, 4037, 1105)  # OPUS_SET_MAX_BANDWIDTH(OPUS_BANDWIDTH_FULLBAND)
            # Set packet loss percentage to 0 (we handle loss via FEC)
            opus_lib.opus_encoder_ctl(self.encoder._state, 4015, 0)  # OPUS_SET_PACKET_LOSS_PERC(0)
            # Enable LSB depth
            opus_lib.opus_encoder_ctl(self.encoder._state, 4033, 24)  # OPUS_SET_LSB_DEPTH(24)
        except Exception:
            pass  # Opus ctl not available or failed, continue with defaults
        self.samples = 0
        self.sequence = 0
        self.serial = int.from_bytes(os.urandom(4), 'little')
        self.error = ''
        self.paused = False
        self.frames = queue.Queue(maxsize=250)
        self.finished = threading.Event()
        self.stopped = threading.Event()
        self.crc_table = []
        for value in range(256):
            crc = value << 24
            for _ in range(8):
                crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
            self.crc_table.append(crc)
        self.file = self.path.open('xb')
        try:
            self._page([b'OpusHead' + struct.pack('<BBHIhB', 1, 1, self.pre_skip, 48000, 0, 0)], 0, 2)
            vendor = b'KapiToshka'
            self._page([b'OpusTags' + struct.pack('<I', len(vendor)) + vendor + struct.pack('<I', 0)], 0)
            self.file.flush()
            self.thread = threading.Thread(target=self._run, name=f'recording-bot-{slot}', daemon=True)
            self.thread.start()
        except BaseException:
            self.file.close()
            raise

    @property
    def active(self):
        return not self.finished.is_set() and not self.error

    def _page(self, packets, granule, flags=0):
        lacing = bytes(value for packet in packets for value in ([255] * (len(packet) // 255) + [len(packet) % 255]))
        header = b'OggS' + struct.pack('<BBQIIIB', 0, flags, granule, self.serial, self.sequence, 0, len(lacing))
        page = bytearray(header + lacing + b''.join(packets))
        crc = 0
        for value in page:
            crc = ((crc << 8) ^ self.crc_table[((crc >> 24) ^ value) & 255]) & 0xffffffff
        struct.pack_into('<I', page, 22, crc)
        self.file.write(page)
        self.sequence += 1

    def submit(self, pcm):
        if not self.active:
            return
        try:
            self.frames.put_nowait(pcm)
        except queue.Full:
            self.error = 'Диск не успевает сохранять запись. Запись остановлена.'
            self.finished.set()
            log.error('Бот %s: %s', self.slot, self.error)

    def _run(self):
        packets = []
        try:
            while not self.finished.is_set() or not self.frames.empty():
                try:
                    pcm = self.frames.get(timeout=.1)
                except queue.Empty:
                    continue
                encoded = self.encoder.encode(pcm, SAMPLES)
                if sum(len(packet) // 255 + 1 for packet in packets) + len(encoded) // 255 + 1 > 255:
                    self._page(packets, self.samples)
                    packets = []
                packets.append(encoded)
                self.samples += SAMPLES
                if len(packets) >= 50:
                    self._page(packets, self.samples)
                    packets = []
                    self.file.flush()
            actual_samples = self.samples
            while self.samples < actual_samples + self.pre_skip or not packets:
                packets.append(self.encoder.encode(SILENCE, SAMPLES))
                self.samples += SAMPLES
            self._page(packets, actual_samples + self.pre_skip, 4)
            self.file.flush()
        except Exception as exc:
            self.error = f'Запись остановлена: {type(exc).__name__}.'
            log.error('Бот %s: %s', self.slot, self.error)
        finally:
            self.file.close()
            self.finished.set()
            self.stopped.set()

    def close(self):
        self.finished.set()
        self.thread.join(timeout=15)
        if self.thread.is_alive():
            raise RuntimeError('Запись ещё сохраняется. Проверьте доступ к диску.')
        if self.error:
            raise RuntimeError(self.error)
        return self.path


class NotificationFilter:
    LOOKAHEAD = 1920
    missing_references = set()

    def __init__(self, reference):
        self.lock = threading.RLock()
        self.reference = np.asarray(reference, dtype=np.float64)
        self.prefix = self.reference[:1920] - np.mean(self.reference[:1920])
        self.energy = float(np.dot(self.prefix, self.prefix))
        if self.energy <= 0 or not np.isfinite(self.energy):
            raise ValueError('Звуковой образец не содержит сигнала для распознавания')
        self.spectra = {}
        self.variants = np.array([np.interp(np.arange(1920) * ratio,
            np.arange(len(self.reference)), self.reference) for ratio in (.97, .98, 1.02, 1.03)])
        self.variants -= self.variants.mean(axis=1, keepdims=True)
        self.variant_energy = np.sum(self.variants * self.variants, axis=1)
        self.variant_spectra = {}
        self.body = np.array(self.reference[1920:3840], copy=True)
        if len(self.body) == 1920:
            self.body -= self.body.mean()
        self.body_energy = float(np.dot(self.body, self.body)) if len(self.body) == 1920 else 0
        self.body_spectra = {}
        self.detected = 0
        self.reset()

    def reset(self):
        with self.lock:
            self.pending = np.empty(0, dtype=np.float64)
            self.remaining = np.empty(0, dtype=np.float64)
            self.skip_output = 0

    def suppress_pending_output(self):
        with self.lock:
            self.skip_output = len(self.pending)

    def discard(self, samples):
        # Drop stale playback history without forgetting an already recognised notification.
        with self.lock:
            self.pending = np.empty(0, dtype=np.float64)
            self.skip_output = 0
            self.remaining = self.remaining[min(max(0, samples), len(self.remaining)):]

    @classmethod
    def load(cls):
        import wave
        try:
            with wave.open(str(ROOT / 'notification-reference.wav'), 'rb') as sound:
                if sound.getframerate() != 48000 or sound.getnchannels() != 1 or sound.getsampwidth() != 2:
                    raise ValueError('Нужен PCM 48000 Hz mono s16le')
                reference = np.frombuffer(sound.readframes(sound.getnframes()), dtype='<i2').astype(np.float64)
            audible = np.flatnonzero(abs(reference) >= 20)
            if not len(audible):
                raise ValueError('Звуковой образец пуст')
            reference = reference[audible[0]:audible[-1] + 1]
            if not 1920 <= len(reference) <= 96000:
                raise ValueError('Некорректная длина звукового образца')
            return cls(reference)
        except (OSError, EOFError, wave.Error, ValueError):
            path = str(ROOT / 'notification-reference.wav')
            if path not in cls.missing_references:
                cls.missing_references.add(path)
                logging.getLogger(__name__).warning('Фильтр уведомлений: notification-reference.wav недоступен или повреждён; требуется исходный звуковой образец.')
            return None

    def process(self, pcm):
        with self.lock:
            return self._process(pcm)

    def _process(self, pcm):
        incoming = np.frombuffer(pcm, dtype='<i2').astype(np.float64)
        if len(self.remaining):
            size = min(len(incoming), len(self.remaining))
            incoming[:size] = 0
            self.remaining = self.remaining[size:]
        self.pending = np.concatenate((self.pending, incoming))
        valid = len(self.pending) - len(self.prefix) + 1
        emit = len(self.pending) - len(self.prefix) - self.LOOKAHEAD
        if emit <= 0:
            return b''
        if not len(self.remaining) and np.any(self.pending):
            width = 1 << (len(self.pending) + len(self.prefix) - 2).bit_length()
            if width not in self.spectra:
                self.spectra[width] = np.fft.rfft(self.prefix[::-1], width)
            spectrum = np.fft.rfft(self.pending, width)
            correlation = np.fft.irfft(spectrum * self.spectra[width], width)
            correlation = correlation[len(self.prefix) - 1:len(self.prefix) - 1 + valid]
            sums = np.concatenate(([0.], np.cumsum(self.pending ** 2)))
            powers = sums[len(self.prefix):len(self.prefix) + valid] - sums[:valid]
            levels = np.concatenate(([0.], np.cumsum(self.pending)))
            totals = levels[len(self.prefix):len(self.prefix) + valid] - levels[:valid]
            powers = np.maximum(0, powers - totals * totals / len(self.prefix))
            scores = correlation / np.sqrt(np.maximum(powers * self.energy, 1.))
            position = int(np.argmax(np.abs(scores)))
            gain = correlation[position] / self.energy
            matched = abs(scores[position]) >= .97 and .001 <= abs(gain) <= 8
            duration = len(self.reference)
            if not matched:
                if width not in self.variant_spectra:
                    self.variant_spectra[width] = np.fft.rfft(self.variants[:, ::-1], width, axis=1)
                alternatives = np.fft.irfft(spectrum[None, :] * self.variant_spectra[width], width, axis=1)
                alternatives = alternatives[:, len(self.prefix) - 1:len(self.prefix) - 1 + valid]
                scores = alternatives / np.sqrt(np.maximum(powers[None, :] * self.variant_energy[:, None], 1.))
                variant, candidate = np.unravel_index(np.argmax(np.abs(scores)), scores.shape)
                gain = alternatives[variant, candidate] / self.variant_energy[variant]
                matched = abs(scores[variant, candidate]) >= .97 and .001 <= abs(gain) <= 8
                if matched:
                    position = int(candidate)
                    duration = math.ceil(len(self.reference) / (.97, .98, 1.02, 1.03)[variant])
            if not matched and self.body_energy and valid > len(self.prefix):
                if width not in self.body_spectra:
                    self.body_spectra[width] = np.fft.rfft(self.body[::-1], width)
                offset = len(self.prefix)
                body = np.fft.irfft(spectrum * self.body_spectra[width], width)
                body = body[2 * offset - 1:offset - 1 + valid]
                body_scores = body / np.sqrt(np.maximum(powers[offset:] * self.body_energy, 1.))
                candidate = int(np.argmax(np.abs(body_scores)))
                gain = body[candidate] / self.body_energy
                matched = abs(body_scores[candidate]) >= .97 and .001 <= abs(gain) <= 8
                if matched:
                    position = candidate
            if matched:
                start = max(0, position - self.LOOKAHEAD)
                end = position + duration + 4800
                self.pending[start:min(end, len(self.pending))] = 0
                self.remaining = np.zeros(max(0, end - len(self.pending)))
                self.detected += 1
        skip = min(emit, self.skip_output)
        self.skip_output -= skip
        output = np.clip(np.rint(self.pending[skip:emit]), -32768, 32767).astype('<i2').tobytes()
        self.pending = self.pending[emit:]
        return output

class AudioRouter:

    def __init__(self, jitter_frames=0, discord_jitter_frames=None, *, channels=2):
        self.lock = threading.Lock()
        self.jitter_frames = jitter_frames
        self.discord_jitter_frames = jitter_frames if discord_jitter_frames is None else discord_jitter_frames
        self.discord_short_gaps = 0
        self.remote = [FrameBuffer(jitter_frames) for _ in range(channels)]
        self.members = {}
        self.monitor_jitter = FrameBuffer(jitter_frames) if jitter_frames else None
        self.monitor = self.monitor_jitter.frames if self.monitor_jitter is not None else deque(maxlen=6)
        self.monitor_enabled = True
        self.discord_frames = 0
        self.discord_enabled = True
        self.recording = None
        self.record_members = {}
        self.recording_call_active = None
        self.recording_leg_mask = None

    def can_record_call(self):
        return self.recording_call_active is None or self.recording_call_active()

    def feed_record_discord(self, user_id, pcm):
        if not pcm or len(pcm) % 4 or len(pcm) > 19200:
            return
        with self.lock:
            if self.recording is None or not self.recording.active or not self.can_record_call():
                return
            if len(self.record_members) >= 100 and user_id not in self.record_members:
                return
            stereo = np.frombuffer(pcm, dtype='<i2').reshape(-1, 2)
            mono = np.mean(stereo.astype(np.float32), axis=1).astype('<i2').tobytes()
            buffer, _ = self.record_members.get(user_id, (FrameBuffer(self.jitter_frames), 0))
            buffer.put(mono)
            self.record_members[user_id] = buffer, time.monotonic()

    def feed_remote(self, index: int, pcm: bytes):
        if len(pcm) % 2 or len(pcm) > 19200:
            return
        with self.lock:
            self.remote[index].put(pcm)

    def feed_discord(self, user_id: int, pcm: bytes):
        if not pcm or len(pcm) % 4 or len(pcm) > 19200:
            return
        # Fast stereo to mono conversion without intermediate float32
        stereo = np.frombuffer(pcm, dtype=np.int16).reshape(-1, 2)
        mono = np.mean(stereo, axis=1, dtype=np.int16).tobytes()
        with self.lock:
            if not self.discord_enabled:
                return
            if len(self.members) >= 100 and user_id not in self.members:
                return
            now = time.monotonic()
            entry = self.members.get(user_id)
            if entry is None:
                buffer = FrameBuffer(self.discord_jitter_frames)
                self.members[user_id] = (buffer, now)
            else:
                buffer, previous = entry
                if buffer.starved and now - previous < 0.16:
                    self.discord_short_gaps += 1
                buffer.starved = False
                self.members[user_id] = (buffer, now)
            buffer.put(mono)
            self.discord_frames += 1

    def tick(self, enabled=None):
        with self.lock:
            if enabled is None:
                enabled = (True,) * len(self.remote)
            now = time.monotonic()
            # Fast cleanup: only iterate once
            active_members = {}
            members_frames = []
            for key, (buffer, timestamp) in self.members.items():
                if now - timestamp < 0.5:
                    active_members[key] = (buffer, timestamp)
                    members_frames.append(buffer.pop())
            self.members = active_members
            
            remote_frames = []
            for i, buffer in enumerate(self.remote):
                if enabled[i]:
                    remote_frames.append(buffer.pop())
                else:
                    remote_frames.append(SILENCE)
            
            # Monitor mix
            if self.monitor_enabled:
                self.monitor.append(mix(*remote_frames))
            else:
                self.monitor.append(SILENCE)
            
            # Recording
            recording = self.recording
            recorded = None
            if recording and recording.active:
                recording.paused = not self.can_record_call()
                if not recording.paused:
                    mask = self.recording_leg_mask() if self.recording_leg_mask else enabled
                    record_sources = []
                    for i, frame in enumerate(remote_frames):
                        if mask[i]:
                            record_sources.append(frame)
                    for entry in self.record_members.values():
                        record_sources.append(entry[0].pop())
                    recorded = mix(*record_sources) if record_sources else None
            
            # Output mix for each channel
            out_channels = len(self.remote)
            outputs = []
            for i in range(out_channels):
                if enabled[i]:
                    # Mix all remote except this one + members
                    sources = []
                    for j, frame in enumerate(remote_frames):
                        if j != i:
                            sources.append(frame)
                    sources.extend(members_frames)
                    outputs.append(mix(*sources))
                else:
                    outputs.append(SILENCE)
            
            if recorded is not None:
                recording.submit(recorded)
            return tuple(outputs)

    def clear(self, index=None, *, clear_monitor=False):
        with self.lock:
            if index is None:
                self.remote = [FrameBuffer(self.jitter_frames) for _ in self.remote]
                self.members.clear()
            else:
                self.remote[index] = FrameBuffer(self.jitter_frames)
            if index is None or clear_monitor:
                self.monitor.clear()
                if self.monitor_jitter is not None:
                    self.monitor_jitter.started = False

    def read_monitor(self):
        with self.lock:
            if self.monitor_jitter is not None:
                mono = self.monitor_jitter.pop() if self.monitor_enabled else SILENCE
            elif len(self.monitor) > 4:
                while len(self.monitor) > 2:
                    self.monitor.popleft()
                mono = self.monitor.popleft() if self.monitor_enabled else SILENCE
            else:
                mono = self.monitor.popleft() if self.monitor and self.monitor_enabled else SILENCE
        return np.repeat(np.frombuffer(mono, dtype='<i2'), 2).astype('<i2').tobytes()

class MonitorSource(discord.AudioSource):

    def __init__(self, router):
        self.router = router
        self.closed = False

    def read(self):
        return b'' if self.closed else self.router.read_monitor()

    def cleanup(self):
        self.closed = True


class DiagnosticVoiceConnectionState(discord.voice_state.VoiceConnectionState):
    def _diagnostic_fields(self):
        websocket = getattr(self, 'ws', None)
        fields = {
            'bot_slot': getattr(getattr(self.voice_client, 'client', None), 'slot', None),
            'guild_id': getattr(getattr(self.voice_client, 'guild', None), 'id', None),
            'channel_id': getattr(getattr(self.voice_client, 'channel', None), 'id', None),
            'state': getattr(self.state, 'name', str(self.state)),
            'gateway_voice_state_received': bool(self.session_id),
            'gateway_voice_server_received': bool(self.endpoint),
            'udp_discovery_received': bool(self.ip),
            'voice_key_received': getattr(websocket, 'secret_key', None) is not None,
        }
        fields['waiting_for'] = next((name for key, name in (
            ('gateway_voice_state_received', 'gateway_voice_state'),
            ('gateway_voice_server_received', 'gateway_voice_server'),
            ('udp_discovery_received', 'udp_discovery'),
            ('voice_key_received', 'voice_session_key'),
        ) if not fields[key]), 'none')
        return fields

    async def _connect(self, reconnect, timeout, self_deaf, self_mute, resume):
        started = time.monotonic()
        try:
            await super()._connect(reconnect, timeout, self_deaf, self_mute, resume)
        except Exception as exc:
            fields = self._diagnostic_fields()
            diagnostic_error('discord.voice_handshake_failed', exc,
                             elapsed_ms=round((time.monotonic() - started) * 1000),
                             reconnect=reconnect, resume=resume, **fields)
            try:
                setattr(exc, 'voice_handshake_diagnostics', fields)
            except Exception:
                pass
            raise
        else:
            diagnostic_event('discord.voice_handshake_ready',
                             elapsed_ms=round((time.monotonic() - started) * 1000),
                             reconnect=reconnect, resume=resume, **self._diagnostic_fields())


class BridgeVoiceClient(voice_recv.VoiceRecvClient):

    def create_connection_state(self):
        from discord.ext.voice_recv.gateway import hook
        return DiagnosticVoiceConnectionState(self, hook=hook)

    def _remove_ssrc(self, *, user_id):
        with self.__dict__.setdefault('_nekto_reader_lock', threading.RLock()):
            ssrc = self._id_to_ssrc.pop(user_id, None)
            if ssrc is None:
                return
            try:
                reader = getattr(self, '_reader', None)
                if reader:
                    reader.speaking_timer.drop_ssrc(ssrc)
            finally:
                self._ssrc_to_id.pop(ssrc, None)

    def play(self, source, **kwargs):
        self._monitor_active = None
        self._monitor_last_sound = -float('inf')
        return super().play(source, **kwargs)

    def send_audio_packet(self, data, *, encode=True):
        player = self._player
        if encode and player and isinstance(player.source, MonitorSource):
            samples = np.frombuffer(data, dtype='<i2').astype(np.float32)
            rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0
            now = time.monotonic()
            if rms > 0:
                self._monitor_last_sound = now
            active = now - self._monitor_last_sound < 0.25
            if active != self._monitor_active:
                if self._monitor_active and not active:
                    for _ in range(5):
                        super().send_audio_packet(discord.player.OPUS_SILENCE, encode=False)
                player._speak(discord.enums.SpeakingState.voice if active else discord.enums.SpeakingState.none)
                self._monitor_active = active
            if not active:
                self.checked_add('timestamp', discord.opus.Encoder.SAMPLES_PER_FRAME, 4294967295)
                return
        return super().send_audio_packet(data, encode=encode)

    async def connect(self, *, timeout=30.0, reconnect=True, **kwargs):
        """Override connect to apply Opus encoder optimizations after connection."""
        voice = await super().connect(timeout=timeout, reconnect=reconnect, **kwargs)
        # Apply Opus encoder optimizations for minimum latency
        try:
            opus_lib = discord.opus._lib
            # Get the encoder from the voice client
            if hasattr(voice, '_encoder') and voice._encoder:
                enc = voice._encoder
                # Disable DTX - adds latency
                opus_lib.opus_encoder_ctl(enc._state, 4029, 0)  # OPUS_SET_DTX(0)
                # Fastest encoding complexity
                opus_lib.opus_encoder_ctl(enc._state, 4011, 0)  # OPUS_SET_COMPLEXITY(0)
                # Fullband
                opus_lib.opus_encoder_ctl(enc._state, 4037, 1105)  # OPUS_BANDWIDTH_FULLBAND
                # No expected packet loss (we use FEC)
                opus_lib.opus_encoder_ctl(enc._state, 4015, 0)  # OPUS_SET_PACKET_LOSS_PERC(0)
        except Exception:
            pass
        return voice

class PacketLossFilter(logging.Filter):

    def __init__(self):
        super().__init__()
        self.last_report = -float('inf')
        self.lost = 0
        self.lock = threading.Lock()

    def filter(self, record):
        if not str(record.msg).startswith('%s packets were lost being flushed'):
            return True
        with self.lock:
            self.lost += int(record.args[0])
            now = time.monotonic()
            if now - self.last_report < 30:
                return False
            record.msg = 'Потеря пакетов Discord: %s. Возможны короткие пропуски звука.'
            record.args = (self.lost,)
            self.lost = 0
            self.last_report = now
            return True
class CryptoLogFilter(logging.Filter):
    def __init__(self):
        super().__init__()
        self.last_report = -float('inf')
        self.count = 0
        self.lock = threading.Lock()

    def filter(self, record):
        if str(record.msg).startswith('CryptoError details:'):
            return False
        if str(record.msg) != 'CryptoError decoding packet data':
            return True
        with self.lock:
            self.count += 1
            if self.count < 10 or time.monotonic() - self.last_report < 30:
                return False
            record.msg = 'Не удалось расшифровать %s пакетов Discord. Ключ приёмника проверяется автоматически.'
            record.args = (self.count,)
            record.levelno = logging.WARNING
            record.levelname = 'WARNING'
            self.last_report = time.monotonic()
            self.count = 0
            return True


class VoiceReconnectLogFilter(logging.Filter):
    def __init__(self):
        super().__init__()
        self.last_network_report = {}
        self.network_repeats = {}
        self.lock = threading.Lock()

    def filter(self, record):
        if record.msg == 'Could not connect to voice... Retrying...':
            key = record.name, 'voice-handshake'
            with self.lock:
                now = time.monotonic()
                if now - self.last_network_report.get(key, -float('inf')) < 60:
                    return False
                self.last_network_report[key] = now
            record.msg = 'Discord: подключение к голосовому серверу не завершилось. Повтор уже запущен.'
            return True
        if record.exc_info and str(record.msg) in (
                'Attempting a reconnect in %.2fs', 'Error connecting to voice... disconnecting',
                'Disconnected from voice... Reconnecting in %.2fs.'):
            import socket
            error = record.exc_info[1]
            if isinstance(error, (aiohttp.ClientError, socket.gaierror, ConnectionError, TimeoutError)):
                dns = isinstance(error, (aiohttp.ClientConnectorDNSError, socket.gaierror))
                key = record.name, 'dns' if dns else type(error).__name__
                with self.lock:
                    now = time.monotonic()
                    if now - self.last_network_report.get(key, -float('inf')) < 60:
                        return False
                    self.last_network_report[key] = now
                record.msg = ('Discord: не удалось разрешить DNS-имя сервера. Автоматическое переподключение продолжается.'
                              if dns else 'Discord: сетевое соединение прервано (%s). Автоматическое переподключение продолжается.')
                record.args = () if dns else (type(error).__name__,)
                record.levelno = logging.WARNING
                record.levelname = 'WARNING'
                record.exc_info = record.exc_text = None
                return True
        if str(record.msg) != 'Disconnected from voice... Reconnecting in %.2fs.' or not record.exc_info:
            return True
        error = record.exc_info[1]
        if isinstance(error, discord.ConnectionClosed) and error.code == 1006:
            key = record.name, 'voice-1006'
            with self.lock:
                now = time.monotonic()
                if now - self.last_network_report.get(key, -float('inf')) < 60:
                    self.network_repeats[key] = self.network_repeats.get(key, 0) + 1
                    return False
                repeated = self.network_repeats.pop(key, 0)
                self.last_network_report[key] = now
            record.msg = 'Discord: голосовое соединение прервано (1006). Переподключение через %.2f с.'
            if repeated:
                record.msg += ' Повторных обрывов за паузу: %s.'
                record.args = (*record.args, repeated)
        elif isinstance(error, TimeoutError):
            record.msg = 'Discord: голосовой сервер не ответил вовремя. Переподключение через %.2f с.'
        else:
            return True
        record.levelno = logging.WARNING
        record.levelname = 'WARNING'
        record.exc_info = record.exc_text = None
        return True


def discord_gateway_offline(bot):
    ws = getattr(bot, 'ws', None)
    transport = getattr(getattr(getattr(ws, 'socket', None), '_writer', None), 'transport', None)
    return (getattr(bot, 'gateway_disconnected', False)
            or (ws is not None and (not ws.open or (transport is not None and transport.is_closing()))))


def discord_gateway_ready(bot):
    return bot.is_ready() and getattr(bot, 'ws', None) is not None and not discord_gateway_offline(bot)


def voice_transport_ready(voice):
    connection = getattr(voice, '_connection', None)
    socket = getattr(getattr(connection, 'ws', None), 'socket', None)
    runner = getattr(connection, '_runner', None)
    if isinstance(runner, asyncio.Task) and runner.done():
        if not runner.cancelled() and not getattr(voice, '_nekto_gateway_failure_reported', False):
            error = runner.exception()
            if error is not None:
                voice._nekto_gateway_failure_reported = True
                log.warning('Discord: обработчик голосового соединения завершился (%s). Соединение будет восстановлено.', type(error).__name__)
        return False
    return voice.is_connected() and not getattr(socket, 'closed', False)


async def cancel_voice_recovery(voice):
    connection = getattr(voice, '_connection', None)
    tasks = {task for name in ('_runner', '_connector')
             if isinstance(task := getattr(connection, name, None), asyncio.Task)
             and task is not asyncio.current_task()}
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def voice_key_lock(reader):
    lock = getattr(reader, '_nekto_key_lock', None)
    if lock is None:
        lock = reader.__dict__.setdefault('_nekto_key_lock', threading.RLock())
    return lock


def sync_voice_transport_key(reader, mode, key, now):
    from discord.ext.voice_recv.reader import PacketDecryptor
    with voice_key_lock(reader):
        if getattr(reader, '_nekto_transport_key', None) == (mode, key):
            return
        replacement = PacketDecryptor(mode, key)
        if hasattr(reader, '_nekto_transport_key'):
            reader._nekto_previous_key = reader.decryptor, now + 2
        reader.decryptor = replacement
        reader._nekto_transport_key = mode, key
        reader._nekto_crypto_failures = 0
        reader._nekto_crypto_recover = False
        reader.voice_client._nekto_crypto_failed_since = None


def voice_packet_is_rtcp(data):
    # RFC 5761 reserves the full 192..223 range, including feedback (205/206).
    return len(data) >= 2 and 192 <= data[1] <= 223


def decode_voice_transport(reader, data):
    if len(data) < 8 or reader._is_ip_discovery_packet(data) or data[0] >> 6 != 2:
        return None
    with voice_key_lock(reader):
        return _decode_voice_transport(reader, data)


def _decode_voice_transport(reader, data):
    from discord.ext.voice_recv import rtp
    from nacl.exceptions import CryptoError
    rtcp = voice_packet_is_rtcp(data)
    mode = reader.voice_client.mode
    key = bytes(getattr(reader.voice_client, 'secret_key', ()) or ())
    if not mode or len(key) != 32:
        return None
    now = time.monotonic()
    sync_voice_transport_key(reader, mode, key, now)
    previous = getattr(reader, '_nekto_previous_key', None)
    candidates = [reader.decryptor]
    if previous and previous[1] > now:
        candidates.append(previous[0])
    elif previous:
        reader._nekto_previous_key = None
    for decryptor in candidates:
        try:
            if rtcp:
                decrypted = decryptor.decrypt_rtcp(data)
                reader._nekto_rtcp_crypto_failures = 0
                # The pinned SDK only parses 200..204. Authenticated feedback is
                # control traffic, never Opus and never evidence of lost voice.
                return rtp.decode_rtcp(decrypted) if rtp.is_rtcp(data) else None
            else:
                packet = rtp.decode_rtp(data)
                if packet.cc and decryptor.mode.startswith('aead'):
                    packet.header = bytearray(data[:12 + packet.cc * 4])
                packet.decrypted_data = decryptor.decrypt_rtp(packet)
            reader._nekto_crypto_failures = 0
            reader._nekto_crypto_recover = False
            reader.voice_client._nekto_crypto_failed_since = None
            return packet
        except CryptoError:
            continue
    if rtcp:
        reader._nekto_rtcp_crypto_failures = getattr(reader, '_nekto_rtcp_crypto_failures', 0) + 1
        if reader._nekto_rtcp_crypto_failures == 1:
            log.debug('Discord: отклонён служебный RTCP-пакет: проверка подлинности не пройдена.')
        return None
    failures = getattr(reader, '_nekto_crypto_failures', 0) + 1
    if getattr(reader.voice_client, '_nekto_crypto_failed_since', None) is None:
        reader.voice_client._nekto_crypto_failed_since = now
    reader._nekto_crypto_failures = failures
    reader._nekto_crypto_recover = failures >= 10
    if failures >= 10 and now - getattr(reader.voice_client, '_nekto_crypto_reported', -float('inf')) >= 30:
        reader.voice_client._nekto_crypto_reported = now
        slot = getattr(getattr(reader.voice_client, 'client', None), 'slot', '?')
        log.error('Бот %s: Discord: серия голосовых пакетов не расшифрована. Приёмник будет восстановлен автоматически.', slot)
    return None


def install_voice_key_sync():
    from discord.ext.voice_recv import rtp
    from discord.ext.voice_recv.reader import AudioReader, SpeakingTimer, UDPKeepAlive
    from discord.ext.voice_recv.router import PacketRouter, SinkEventRouter
    if getattr(AudioReader.callback, '_nekto_key_sync', False):
        return
    if version('discord-ext-voice-recv') != '0.5.2a179':
        raise RuntimeError('Voice receive patch requires discord-ext-voice-recv==0.5.2a179')
    original_init = AudioReader.__init__
    original_listen = voice_recv.VoiceRecvClient.listen
    original_stop_listening = voice_recv.VoiceRecvClient.stop_listening
    original_notify = SpeakingTimer.notify

    def reader_lock(voice):
        return voice.__dict__.setdefault('_nekto_reader_lock', threading.RLock())

    def listen(voice, sink, *, after=None):
        with reader_lock(voice):
            return original_listen(voice, sink, after=after)

    def stop_listening(voice):
        with reader_lock(voice):
            return original_stop_listening(voice)

    def stop_current_reader(reader):
        voice = reader.voice_client
        with reader_lock(voice):
            if getattr(voice, '_reader', None) is reader:
                voice.stop_listening()

    def packet_router_run(self):
        try:
            self._do_run()
        except Exception as exc:
            logging.getLogger('discord.ext.voice_recv.router').exception('Error in %s loop', self)
            self.reader.error = exc
        finally:
            # SDK stop is asynchronous: a retired router must not stop its successor.
            stop_current_reader(self.reader)
            self.waiter.clear()

    def event_router_run(self):
        try:
            self._do_run()
        except Exception as exc:
            logging.getLogger('discord.ext.voice_recv.router').exception('Error in %s', self.name)
            self.reader.error = exc
            stop_current_reader(self.reader)

    def keepalive_run(self):
        logger = logging.getLogger('discord.ext.voice_recv.reader')
        while not self._end_thread.is_set():
            voice = self.voice_client
            if not voice.is_connected():
                voice.wait_until_connected(timeout=.5)
                continue
            try:
                packet = self.counter.to_bytes(8, 'big')
            except OverflowError:
                self.counter = 0
                continue
            try:
                connection = voice._connection
                connection.socket.sendto(packet, (connection.endpoint_ip, connection.voice_port))
            except Exception as exc:
                logger.debug('Error sending keepalive to socket: %s: %s', type(exc).__name__, exc)
                self._end_thread.wait(.5)
            else:
                self.counter += 1
                self._end_thread.wait(self.delay)

    def speaking_notify(self, ssrc=None):
        if self._end_thread.is_set():
            self.speaking_timer_event.set()
            return
        try:
            return original_notify(self, ssrc)
        finally:
            if self._end_thread.is_set():
                self.speaking_timer_event.set()

    def speaking_stop(self):
        self._end_thread.set()
        # A persistent wake survives a stop that races with the initial wait.
        self.speaking_timer_event.set()

    def initialize(self, sink, voice_client, *, after=None):
        original_init(self, sink, voice_client, after=after)
        self._nekto_key_lock = threading.RLock()
        self._nekto_transport_key = voice_client.mode, bytes(voice_client.secret_key)

    def update_key(self, key):
        key = bytes(key)
        if len(key) == 32 and self.voice_client.mode:
            sync_voice_transport_key(self, self.voice_client.mode, key, time.monotonic())

    def callback(self, data):
        try:
            packet = decode_voice_transport(self, data)
            if not packet or self.error:
                return
            if voice_packet_is_rtcp(data):
                self.packet_router.feed_rtcp(packet)
            else:
                ssrc = packet.ssrc
                if ssrc not in self.voice_client._ssrc_to_id and packet.is_silence():
                    return
                self.speaking_timer.notify(ssrc)
                self.packet_router.feed_rtp(packet)
        except (ValueError, IndexError, struct.error):
            return
        except Exception as exc:
            self.error = exc
            log.error('Discord: приём аудио прерван (%s).', type(exc).__name__)
            self.stop()

    callback._nekto_key_sync = True
    voice_recv.VoiceRecvClient.listen = listen
    voice_recv.VoiceRecvClient.stop_listening = stop_listening
    PacketRouter.run = packet_router_run
    SinkEventRouter.run = event_router_run
    UDPKeepAlive.delay = 3
    UDPKeepAlive.run = keepalive_run
    SpeakingTimer.notify = speaking_notify
    SpeakingTimer.stop = speaking_stop
    AudioReader.__init__ = initialize
    AudioReader.callback = callback
    AudioReader.update_secret_key = update_key

_INSTALL_LOCK = threading.Lock()

def _decrypt_for_decoder(decoder, packet) -> bool:
    if not packet:
        return True
    vc = decoder.sink.voice_client
    connection = vc._connection
    session = connection.dave_session
    protocol = connection.dave_protocol_version
    if session is None:
        return protocol == 0
    user_id = vc._get_id_from_ssrc(decoder.ssrc)
    if user_id is None:
        return False
    decoder.set_user_id(user_id)
    payload = packet.decrypted_data
    if not payload:
        return False
    try:
        opus = session.decrypt(user_id, davey.MediaType.audio, bytes(payload))
        if not opus:
            return False
        if opus == payload:
            if not session.can_passthrough(user_id):
                return False
    except Exception:
        return False
    packet.decrypted_data = opus
    return True

def install_decoder_drain():
    if getattr(PacketDecoder._get_next_packet, '_nekto_drain', False):
        return
    original_flag = PacketDecoder._flag_ready_state
    original_reset = PacketDecoder.reset
    original_destroy = PacketDecoder.destroy
    original_decode = PacketDecoder._decode_packet

    def next_packet(self, timeout):
        for _ in range(32):
            packet = getattr(self, '_nekto_held', None)
            self._nekto_held = None
            if packet is None:
                pending = getattr(self, '_nekto_pending', None)
                packet = pending.popleft() if pending else self._buffer.pop(timeout=timeout)
                if packet is None and self._buffer:
                    self._nekto_pending = deque(self._buffer.flush())
                    packet = self._nekto_pending.popleft() if self._nekto_pending else None
            if packet is None:
                return None
            if not packet:
                return self._make_fakepacket()
            gap = (packet.sequence - self._last_seq) & 0xffff
            if self._last_seq >= 0 and (gap == 0 or gap >= 0x8000):
                continue
            if self._last_seq >= 0 and 1 < gap <= 4:
                self._nekto_held = packet
                self._nekto_missing_packets = getattr(self, '_nekto_missing_packets', 0) + 1
                return self._make_fakepacket()
            return packet
        return None

    def decode(self, packet):
        held = getattr(self, '_nekto_held', None)
        if not packet and held and held.sequence == ((packet.sequence + 1) & 0xffff):
            return packet, self._decoder.decode(held.decrypted_data, fec=True)
        return original_decode(self, packet)

    def flag(self):
        if getattr(self, '_nekto_pending', None) or getattr(self, '_nekto_held', None):
            self.router.waiter.register(self)
        else:
            original_flag(self)

    def reset(self):
        self._nekto_pending = deque()
        self._nekto_held = None
        return original_reset(self)

    def destroy(self):
        self._nekto_pending = deque()
        self._nekto_held = None
        return original_destroy(self)

    next_packet._nekto_drain = True
    PacketDecoder._get_next_packet = next_packet
    PacketDecoder._decode_packet = decode
    PacketDecoder._flag_ready_state = flag
    PacketDecoder.reset = reset
    PacketDecoder.destroy = destroy

def install_dave_receive() -> bool:
    with _INSTALL_LOCK:
        original = PacketDecoder.push_packet
        if getattr(original, '_nekto_dave_receive', False):
            return False
        if version('discord-ext-voice-recv') != '0.5.2a179':
            raise RuntimeError('DAVE receive patch requires discord-ext-voice-recv==0.5.2a179')

        def push_packet(self, packet):
            if _decrypt_for_decoder(self, packet):
                return original(self, packet)
        push_packet._nekto_dave_receive = True
        push_packet.__name__ = original.__name__
        push_packet.__doc__ = original.__doc__
        PacketDecoder.push_packet = push_packet
        return True
ROOT = Path(__file__).resolve().parent
URL = 'https://nekto.me/audiochat#/'
CONTROL_ROLE_ID = 1556263325292298241
STARTUP_PANEL_CHANNEL_ID = 1556255707903557692
ACCESS_GUIDE_CHANNEL_ID = 1559691259407499437
VOICE_CONNECT_TIMEOUT = 5.0
PANEL_ACTION_FAILED = 'Не удалось выполнить действие. Повторите попытку.'


def interaction_reply_expired(error):
    return isinstance(error, discord.HTTPException) and error.code in (10015, 10062, 50027)


async def send_interaction_error(interaction, message=PANEL_ACTION_FAILED, *, deferred=None):
    try:
        if deferred is None:
            deferred = interaction.response.is_done()
        if deferred:
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except Exception as exc:
        level = logging.DEBUG if interaction_reply_expired(exc) or isinstance(exc, discord.InteractionResponded) else logging.WARNING
        log.log(level, 'Ответ об ошибке Discord не доставлен (%s, код %s).',
                type(exc).__name__, getattr(exc, 'code', '—'))
PANEL_ACTION_PENDING = 'Подождите, выполняется предыдущее действие.'
CAPTCHA_REQUIRED = 'Пройдите капчу'
CAPTCHA_WAITING = 'Подождите, капча решается вручную (обычно 20–30 с).'
CAPTCHA_STILL_WAITING = 'Подождите, ручная проверка капчи ещё не завершена.'
SEARCH_AFTER_CAPTCHA = 'Капча пройдена. Нажмите «Поиск».'
SEARCH_CONFIRMING = 'Сайт подтверждает запуск поиска…'
SEARCH_SITE_DISCONNECTED = 'Связь с сайтом прервана. Нажмите «Поиск».'


def captcha_panel_status(leg):
    since = leg.captcha_since
    return CAPTCHA_STILL_WAITING if since is not None and time.monotonic() - since >= 30 else CAPTCHA_WAITING


def browser_action_feedback(error):
    message = str(error).rstrip('.')
    if message == CAPTCHA_REQUIRED:
        return CAPTCHA_WAITING
    if message == 'Бан':
        return 'Сайт ограничил доступ.'
    if isinstance(error, BrowserActionUnconfirmed):
        return 'Нажатие уже отправлено. Дождитесь обновления статуса.'
    if isinstance(error, (TimeoutError, BrowserClickUnavailable)):
        return 'Браузер не подтвердил действие. Проверьте статус перед повтором.'
    return None


class PanelBrowserFeedback(RuntimeError):
    def __init__(self, details, message, *, unexpected):
        super().__init__(details)
        self.user_message = message
        self.unexpected = unexpected


def control_allowed(interaction):
    owner_id = getattr(interaction.guild, 'owner_id', None)
    if owner_id and interaction.user.id == owner_id:
        return True
    # Check for admin roles from environment
    admin_role_ids_env = os.getenv('KAPITOSHKA_ADMIN_ROLE_IDS', '').strip()
    if admin_role_ids_env:
        admin_role_ids = set()
        for part in admin_role_ids_env.split(','):
            part = part.strip()
            if part.isdigit():
                admin_role_ids.add(int(part))
        user_role_ids = {role.id for role in getattr(interaction.user, 'roles', [])}
        if admin_role_ids & user_role_ids:
            return True
    return False


async def require_control(interaction):
    client = getattr(interaction, 'client', None)
    if client is not None and getattr(client, 'stopping', False):
        return False
    if client is not None and hasattr(client, 'track_control'):
        client.track_control()
    if control_allowed(interaction):
        return True
    message = 'Эта команда и административное управление доступны только владельцу сервера.'
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)
    return False
NOTIFICATION_URL = 'https://nekto.me/audiochat/sound/connect.mp3'


async def accept_panel_action(bot, interaction, action):
    if action == 'admin_trial':
        return True
    manager = bot.manager
    now = time.monotonic()
    remaining = manager.button_deadlines.get(action, 0) - now
    if remaining > 0 or bot.operation_lock.locked():
        text = PANEL_ACTION_PENDING if bot.operation_lock.locked() else 'Подождите и повторите попытку.'
        await interaction.response.send_message(text, ephemeral=True)
        return False
    manager.button_deadlines[action] = now + (4 if action in ('monitor', 'auto_all') else 8.5 if action == 'skip_all' else 8 if action.startswith(('search_', 'skip_', 'disconnect_')) else 6)
    return True


async def reject_deferred_action(bot, interaction):
    if bot.operation_lock.locked():
        await interaction.followup.send(PANEL_ACTION_PENDING, ephemeral=True)
        return True
    return False



@dataclass
class Leg:
    enabled: bool = True
    auto_search: bool = False
    state: str = 'не запущен'
    started_at: float | None = None
    started_unix: int | None = None
    finished_at: float | None = None
    next_at: float | None = None
    search_started_at: float | None = None
    search_seen: bool = False
    retry_skip_unconfirmed: bool = False
    navigation_busy: bool = False
    search_error: str = ''
    waiting_after_captcha: bool = False
    captcha_since: float | None = None
    captcha_type: str | None = None
    captcha_solved: bool = False
    captcha_checked: int = 0
    captcha_total: int = 0
    captcha_challenge: bool = False
    audio_failures: int = 0
    settings_groups: dict | None = None
    peer_preferences: dict | None = None
    pending_settings: dict | None = None
    settings_revision: int = 0
    settings_editing: bool = False
    auto_failures: int = 0
    error: str = ''
    audio_error: str = ''

@dataclass(frozen=True)
class BrowserChoice:
    name: str
    path: str
    pids: tuple = ()

def find_browsers():
    names = {'chrome': 'Google Chrome', 'opera': 'Opera', 'msedge': 'Microsoft Edge', 'brave': 'Brave', 'vivaldi': 'Vivaldi', 'firefox': 'Mozilla Firefox'}
    found = {}

    def add(name, path, pid=None):
        if not path or not Path(path).is_file():
            return
        key = os.path.normcase(str(Path(path).resolve()))
        item = found.setdefault(key, {'name': name, 'path': str(Path(path).resolve()), 'pids': set()})
        if pid is not None:
            item['pids'].add(int(pid))

    if os.name == 'nt':
        script = "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); Get-Process chrome,opera,msedge,brave,vivaldi,firefox -ErrorAction SilentlyContinue | Select-Object ProcessName,Id,Path | ConvertTo-Json -Compress"
        try:
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], capture_output=True, text=True, encoding='utf-8', timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            records = json.loads(result.stdout or '[]')
            for record in records if isinstance(records, list) else [records]:
                add(names.get(record['ProcessName'], record['ProcessName']), record.get('Path'), record.get('Id'))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        import winreg
        for exe, name in names.items():
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}.exe') as key:
                        add(name, os.path.expandvars(winreg.QueryValue(key, None).strip('"')))
                except OSError:
                    pass
    folders = {'Google/Chrome/Application/chrome.exe': 'Google Chrome', 'Programs/Opera/opera.exe': 'Opera', 'Programs/Opera GX/opera.exe': 'Opera GX', 'Microsoft/Edge/Application/msedge.exe': 'Microsoft Edge', 'BraveSoftware/Brave-Browser/Application/brave.exe': 'Brave', 'Vivaldi/Application/vivaldi.exe': 'Vivaldi', 'Mozilla Firefox/firefox.exe': 'Mozilla Firefox'}
    for base in (os.getenv('ProgramFiles'), os.getenv('ProgramFiles(x86)'), os.getenv('LOCALAPPDATA')):
        if base:
            for relative, name in folders.items():
                add(name, str(Path(base) / relative))
    return sorted((BrowserChoice(item['name'], item['path'], tuple(sorted(item['pids']))) for item in found.values()), key=lambda item: item.name)

def standard_browsers():
    choices = {}
    for choice in find_browsers():
        if not Path(choice.path).resolve().is_relative_to(ROOT / '.tools'):
            choices.setdefault(choice.name.lower(), choice)
    return list(choices.values())


def choose_browser(choices, number, previous=None, *, private=True):
    index = next((i for i, choice in enumerate(choices) if previous and choice.path != previous.path), 0)
    interactive = os.name == 'nt' and sys.stdin.isatty()
    while True:
        if interactive:
            os.system('cls')
        print(f'Выберите браузер для собеседника {number}:', flush=True)
        for i, choice in enumerate(choices):
            running = f'PID {choice.pids[0]}, процессов: {len(choice.pids)}' if choice.pids else 'установлен, сейчас не запущен'
            print(f'{">" if i == index else " "} {i + 1}. {choice.name} — {running}')
        print(f'\n{choices[index].path}')
        print('Будет открыто приватное окно выбранного браузера.' if private else 'Обычный запуск браузера без дополнительных параметров; сайт откроется в его окне.')
        if not interactive:
            try:
                value = int(input('Номер браузера: ')) - 1
                if 0 <= value < len(choices):
                    return choices[value]
            except ValueError:
                pass
            continue
        import msvcrt
        print('↑/↓ — выбор, Enter — подтвердить, Esc — отмена.', flush=True)
        key = msvcrt.getwch()
        if key in ('\x00', '\xe0'):
            arrow = msvcrt.getwch()
            if arrow == 'H':
                index = (index - 1) % len(choices)
            elif arrow == 'P':
                index = (index + 1) % len(choices)
        elif key == '\r':
            return choices[index]
        elif key in ('\x1b', '\x03'):
            raise KeyboardInterrupt

class NativeAudioBuffer(ctypes.Structure):
    _fields_ = [('sr', ctypes.c_int32), ('frames', ctypes.c_int32),
                ('inputs', ctypes.c_int32), ('outputs', ctypes.c_int32),
                ('read', ctypes.POINTER(ctypes.c_float) * 128),
                ('write', ctypes.POINTER(ctypes.c_float) * 128)]


class SampleQueue:
    def __init__(self):
        self.lock = threading.RLock()
        self.frames = deque(maxlen=8)
        self.pending = np.empty(0, dtype=np.float32)

    def put(self, pcm):
        frame = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
        with self.lock:
            self.frames.append(frame)

    def clear(self):
        with self.lock:
            self.frames.clear()
            self.pending = np.empty(0,dtype=np.float32)

    def take(self, size):
        with self.lock:
            return self._take(size)

    def _take(self, size):
        if len(self.frames) > 4:
            self.pending = np.empty(0, dtype=np.float32)
            while len(self.frames) > 3:
                self.frames.popleft()
        result = np.zeros(size, dtype=np.float32)
        used = 0
        while used < size:
            if not len(self.pending):
                try:
                    self.pending = self.frames.popleft()
                except IndexError:
                    break
            count = min(size - used, len(self.pending))
            result[used:used + count] = self.pending[:count]
            self.pending = self.pending[count:]
            used += count
        return result


NATIVE_CHANNELS = (
    ('Voicemeeter Input', 'Voicemeeter Out B1', 10, 40),
    ('Voicemeeter AUX Input', 'Voicemeeter Out B2', 18, 48),
    ('Voicemeeter VAIO3 Input', 'Voicemeeter Out B3', 26, 56),
    ('Voicemeeter In 1', 'Voicemeeter Out A1', 0, 0),
    ('Voicemeeter In 2', 'Voicemeeter Out A2', 2, 8),
    ('Voicemeeter In 3', 'Voicemeeter Out A3', 4, 16),
    ('Voicemeeter In 4', 'Voicemeeter Out A4', 6, 24),
    ('Voicemeeter In 5', 'Voicemeeter Out A5', 8, 32),
)

BANANA_CHANNELS = (
    ('Voicemeeter Input', 'Voicemeeter Out B1', 6, 24),
    ('Voicemeeter AUX Input', 'Voicemeeter Out B2', 14, 32),
    ('Voicemeeter In 1', 'Voicemeeter Out A1', 0, 0),
    ('Voicemeeter In 2', 'Voicemeeter Out A2', 2, 8),
    ('Voicemeeter In 3', 'Voicemeeter Out A3', 4, 16),
)


async def native_audio_call(function, *args):
    # A cancelled reconnect must not unload/close a driver still executing on a worker.
    worker = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.gather(worker, return_exceptions=True)
        raise


class NativeAudioClock:
    def process_audio(self):
        with self.callback_lock:
            for callback in tuple(self.audio_callbacks.values()):
                callback()

    def audio_worker(self):
        with AudioThreadPriority() as priority:
            self.audio_priority = priority.details
            self._audio_worker()

    def _audio_worker(self):
        while not self.stopped.is_set():
            with self.audio_condition:
                self.audio_condition.wait_for(lambda: self.pending_ticks or self.stopped.is_set(), timeout=.1)
                if self.stopped.is_set():
                    return
                if not self.pending_ticks:
                    continue
                self.pending_ticks = 0 if self.pending_ticks > 2 else self.pending_ticks - 1
            try:
                self.process_audio()
            except Exception as exc:
                self.error = f'Ошибка обработки голоса {self.edition} ({type(exc).__name__}).'
                return

    def prime_audio(self, number):
        for output in self.outputs[number * 2:number * 2 + 2]:
            with output.lock:
                output.clear()
                output.put(SILENCE)
                output.put(SILENCE)


class SystemMixer(NativeAudioClock):
    def __init__(self, channels=None, *, potato=None):
        self.channels = channels or (
            ('Voicemeeter Input', 'Voicemeeter Out B1', 6, 24),
            ('Voicemeeter AUX Input', 'Voicemeeter Out B2', 14, 32),
        )
        self.potato = len(self.channels) > 2 if potato is None else potato
        self.received = deque(maxlen=32)
        self.receivers = [(self.received, i) for i in range(len(self.channels))]
        self.outputs = [SampleQueue() for _ in self.channels]
        self.enabled = [True for _ in self.channels]
        self.dll = None
        self.process = None
        self.callback = None
        self.registered = False
        self.sample_rate = 0
        self.last_frame = 0
        self.error = ''
        self.edition = 'Voicemeeter'
        self.audio_callbacks = {}
        self.callback_lock = threading.RLock()
        self.audio_condition = threading.Condition()
        self.stopped = threading.Event()
        self.audio_thread = None
        self.audio_samples = self.audio_ticks = self.pending_ticks = 0

    def set_audio_callback(self, callback):
        with self.callback_lock:
            if callback is None:
                self.audio_callbacks.pop(0, None)
            else:
                if 0 not in self.audio_callbacks and self.registered:
                    self.prime_audio(0)
                self.audio_callbacks[0] = callback
        return True

    def start_audio_worker(self):
        if self.audio_thread and self.audio_thread.is_alive():
            raise RuntimeError('Предыдущий обработчик звука ещё завершает работу.')
        self.stopped.clear()
        self.audio_samples = self.audio_ticks = self.pending_ticks = 0
        self.audio_thread = threading.Thread(target=self.audio_worker, name='Nekto Voicemeeter audio', daemon=True)
        self.audio_thread.start()

    def stop_audio_worker(self):
        self.stopped.set()
        with self.audio_condition:
            self.audio_condition.notify_all()
        if self.audio_thread and self.audio_thread is not threading.current_thread():
            self.audio_thread.join(timeout=1)
        if self.audio_thread and not self.audio_thread.is_alive():
            self.audio_thread = None

    def process_buffer(self, buffer):
        size = buffer.frames
        if not 0 < size <= 8192 or not 0 <= buffer.outputs <= 128:
            self.error = 'Неверный формат аудиобуфера микшера.'
            return
        for i in range(buffer.outputs):
            if buffer.write[i]:
                np.ctypeslib.as_array(buffer.write[i], shape=(size,)).fill(0)
        self.sample_rate = buffer.sr
        if buffer.sr != 48000 or buffer.inputs < (34 if self.potato else 22) or buffer.outputs < (64 if self.potato else 40):
            self.error = f'Микшер должен работать в режиме {"Potato" if self.potato else "Banana"}, 48000 Гц.'
            return
        self.last_frame = time.monotonic()
        for index, (_, _, offset, output) in enumerate(self.channels):
            if self.enabled[index] and buffer.read[offset] and buffer.read[offset + 1]:
                left = np.ctypeslib.as_array(buffer.read[offset], shape=(size,))
                right = np.ctypeslib.as_array(buffer.read[offset + 1], shape=(size,))
                mono = np.nan_to_num((left + right) * 0.5, nan=0.0, posinf=0.0, neginf=0.0)
                pcm = (np.clip(mono, -1, 1) * 32767).astype('<i2').tobytes()
                receiver, local_index = self.receivers[index]
                receiver.append((local_index, pcm))
            outgoing = self.outputs[index].take(size)
            if self.enabled[index]:
                for channel in (output, output + 1):
                    if buffer.write[channel]:
                        np.ctypeslib.as_array(buffer.write[channel], shape=(size,))[:] = outgoing
        self.audio_samples += size
        with self.audio_condition:
            ticks, self.audio_samples = divmod(self.audio_samples, SAMPLES)
            if ticks:
                self.audio_ticks += ticks
                self.pending_ticks = min(4, self.pending_ticks + ticks)
                self.audio_condition.notify()

    def _callback(self, user, command, data, unused):
        if command == 20:
            try:
                self.process_buffer(ctypes.cast(data, ctypes.POINTER(NativeAudioBuffer)).contents)
            except Exception as exc:
                self.error = f'Ошибка аудиомикшера: {type(exc).__name__}.'
        return 0

    async def start(self):
        directory = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'VB' / 'Voicemeeter'
        self.last_frame = 0
        self.error = ''
        library = directory / 'VoicemeeterRemote64.dll'
        if not library.is_file():
            raise RuntimeError('Не установлен Voicemeeter Banana. Запустите setup.bat.')
        executable = directory / ('voicemeeter8_x64.exe' if self.potato else 'voicemeeterpro_x64.exe')
        if not executable.is_file():
            raise RuntimeError('Для нескольких ботов установите Voicemeeter Potato и активируйте VAIOs Extension Potato. Banana обслуживает одну пару. Режим сайта автоматически не включается.')
        self.dll = await native_audio_call(ctypes.WinDLL, str(library))
        self.dll.VBVMR_SetParameterFloat.argtypes = [ctypes.c_char_p, ctypes.c_float]
        self.dll.VBVMR_SetParameterStringW.argtypes = [ctypes.c_char_p, ctypes.c_wchar_p]
        self.dll.VBVMR_GetVoicemeeterType.argtypes = [ctypes.POINTER(ctypes.c_int32)]
        self.callback = ctypes.WINFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p, ctypes.c_int32)(self._callback)
        self.dll.VBVMR_AudioCallbackRegister.argtypes = [ctypes.c_int32, type(self.callback), ctypes.c_void_p, ctypes.c_char_p]
        script = "Get-Process voicemeeter,voicemeeter_x64,voicemeeterpro,voicemeeterpro_x64,voicemeeter8,voicemeeter8_x64 -ErrorAction SilentlyContinue | Select-Object Id | ConvertTo-Json -Compress"
        processes = await asyncio.to_thread(subprocess.run, ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        if json.loads(processes.stdout or '[]'):
            self.dll = None
            raise RuntimeError('Закройте уже запущенный Voicemeeter: бот использует собственный микшер.')
        try:
            result = await native_audio_call(self.dll.VBVMR_Login)
            if result not in (0, 1):
                raise RuntimeError(f'Не удалось подключиться к микшеру ({result}).')
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0
            self.process = subprocess.Popen([str(executable)], cwd=directory, startupinfo=startup, creationflags=getattr(subprocess, 'HIGH_PRIORITY_CLASS', 0x80))
            await asyncio.sleep(1)
            kind = ctypes.c_int32()
            dirty = type_result = -2
            for _ in range(450):
                dirty = await native_audio_call(self.dll.VBVMR_IsParametersDirty)
                if self.process.poll() is not None:
                    raise RuntimeError('Voicemeeter завершился при запуске.')
                type_result = await native_audio_call(self.dll.VBVMR_GetVoicemeeterType, ctypes.byref(kind))
                if dirty >= 0 and type_result == 0 and kind.value == (3 if self.potato else 2):
                    break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError(f'Voicemeeter не установил связь за 90 секунд (связь={dirty}, запрос={type_result}, тип={kind.value}, PID={self.process.pid}). Проверьте аудиодрайвер и свободную память.')
            for index in range(5 if self.potato else 3):
                await native_audio_call(self.set_string, f'Bus[{index}].Device.wdm', '')
                await native_audio_call(self.set_string, f'Strip[{index}].Device.wdm', '')
            for index in range(8 if self.potato else 5):
                for bus in (('A1', 'A2', 'A3', 'A4', 'A5', 'B1', 'B2', 'B3') if self.potato else ('A1', 'A2', 'A3', 'B1', 'B2')):
                    await native_audio_call(self.set_float, f'Strip[{index}].{bus}', 0)
            for index in range(5 if self.potato else 3):
                enabled = int(any(row[2] == index * 2 for row in self.channels))
                await native_audio_call(self.set_float, f'Strip[{index}].VAIO', enabled)
                await native_audio_call(self.set_float, f'Bus[{index}].VAIO', enabled)
            await native_audio_call(self.set_float, 'Option.sr', 48000)
            await native_audio_call(self.set_float, 'Command.Restart', 1)
            await asyncio.sleep(1)
            if await native_audio_call(self.dll.VBVMR_AudioCallbackRegister, 4, self.callback, None, b'Nekto Discord') != 0:
                raise RuntimeError('Аудиоинтерфейс микшера занят другим приложением.')
            self.registered = True
            self.start_audio_worker()
            if await native_audio_call(self.dll.VBVMR_AudioCallbackStart) != 0:
                raise RuntimeError('Не удалось запустить обработку звука.')
            for _ in range(300):
                if self.last_frame:
                    break
                if self.error:
                    raise RuntimeError(self.error)
                await asyncio.sleep(0.1)
            else:
                raise RuntimeError('Микшер не выдаёт звук. Перезагрузите ПК после установки драйвера.')
        except BaseException:
            await asyncio.to_thread(self.close)
            raise

    def set_float(self, key, value):
        if self.dll.VBVMR_SetParameterFloat(key.encode('ascii'), float(value)) != 0:
            raise RuntimeError(f'Не удалось настроить микшер: {key}.')

    def set_string(self, key, value):
        if self.dll.VBVMR_SetParameterStringW(key.encode('ascii'), value) != 0:
            raise RuntimeError(f'Не удалось настроить микшер: {key}.')

    def close(self):
        self.stop_audio_worker()
        if self.dll:
            if self.registered:
                self.dll.VBVMR_AudioCallbackStop()
                self.dll.VBVMR_AudioCallbackUnregister()
                self.registered = False
            if self.process:
                self.dll.VBVMR_SetParameterFloat(b'Command.Shutdown', ctypes.c_float(1))
            self.dll.VBVMR_Logout()
            self.dll = None
        if self.process:
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=3)
            self.process = None
        self.received.clear()
        for output in self.outputs:
            output.clear()


class AudioPolicy:
    # Both interfaces have the same vtable; Windows 10 uses the downlevel IID.
    INTERFACE_IDS = ('ab3d4648-e242-459f-b02f-541c70306324',
                     '2a59116d-6c4f-45e0-a74f-707e3fef9258')

    def __init__(self):
        import uuid
        self.api = ctypes.WinDLL('combase')
        self.api.RoInitialize.argtypes = [ctypes.c_uint32]
        result = self.api.RoInitialize(1)
        self.initialized = result >= 0
        if result < 0 and result != -2147417850:
            raise RuntimeError('Не удалось открыть аудионастройки Windows.')
        self.api.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self.api.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self.api.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
        self.api.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        self.api.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.pointer = ctypes.c_void_p()
        name = self.string('Windows.Media.Internal.AudioPolicyConfig')
        try:
            for interface_id in self.INTERFACE_IDS:
                guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(interface_id).bytes_le)
                result = self.api.RoGetActivationFactory(name, guid, ctypes.byref(self.pointer))
                if result >= 0 and self.pointer:
                    self.interface_id = interface_id
                    break
            else:
                self.close()
                raise RuntimeError(f'Windows не открыла интерфейс маршрутизации звука (0x{result & 0xffffffff:08X}). '
                                   'Нужна Windows 10 версии 1803 или новее, с работающей службой Windows Audio. '
                                   'Это ошибка доступа к аудионастройкам, а не несовместимость виртуального кабеля.')
        finally:
            self.api.WindowsDeleteString(name)

    def string(self, value):
        handle = ctypes.c_void_p()
        if self.api.WindowsCreateString(value, len(value), ctypes.byref(handle)) < 0:
            raise RuntimeError('Не удалось открыть аудионастройки Windows.')
        return handle

    def method(self, slot, *args):
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, *args)(table[slot])

    def get(self, pid, direction, role):
        output = ctypes.c_void_p()
        result = self.method(26, ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p))(
            self.pointer, pid, 0 if direction == 'Render' else 1, role, ctypes.byref(output))
        if result in (-2147023728, -2147024894):
            return None
        if result < 0:
            raise RuntimeError(f'Не удалось прочитать аудионастройку выбранного браузера (0x{result & 0xffffffff:08X}).')
        if not output:
            return None
        try:
            size = ctypes.c_uint32()
            pointer = self.api.WindowsGetStringRawBuffer(output, ctypes.byref(size))
            return ctypes.wstring_at(pointer, size.value) if pointer else None
        finally:
            self.api.WindowsDeleteString(output)

    def set(self, pid, direction, role, device):
        value = self.string(device) if device else ctypes.c_void_p()
        try:
            result = self.method(25, ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32, ctypes.c_void_p)(
                self.pointer, pid, 0 if direction == 'Render' else 1, role, value)
        finally:
            if value:
                self.api.WindowsDeleteString(value)
        if result < 0:
            raise RuntimeError(f'Windows не применила аудиомаршрут: PID {pid}, {direction}, роль {role} (0x{result & 0xffffffff:08X}).')

    def close(self):
        if self.pointer:
            self.method(2)(self.pointer)
            self.pointer = ctypes.c_void_p()
        if self.initialized:
            self.api.RoUninitialize()
            self.initialized = False


class BrowserAudioPending(RuntimeError):
    """A live browser has not created a Windows audio session yet."""


class WindowsAudioRoutes:
    device_cache = {}
    device_cache_lock = threading.Lock()
    browser_cache = None
    browser_cache_lock = threading.Lock()

    def __init__(self, choices):
        self.choices = choices
        self.tool = ROOT / '.tools' / 'audio' / 'SoundVolumeView.exe'
        self.assigned = []
        self.state = ROOT / '.tools' / 'audio' / 'restore-routes.json'
        self.session_started = False
        self.last_pending = None
        self.lock = threading.RLock()
        self.active_paths = set()
        self.channels = SystemMixer().channels

    def run(self, *args):
        subprocess.run([str(self.tool), *map(str, args)], check=True, timeout=45,
                       creationflags=subprocess.CREATE_NO_WINDOW)

    def devices(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix='nekto-audio-') as directory:
            target = Path(directory) / 'devices.json'
            self.run('/sjson', target, '/SaveFileEncoding', '3')
            return json.loads(target.read_text(encoding='utf-8-sig'))

    def cached_devices(self):
        reader = getattr(self.devices, '__func__', self.devices)
        key = (str(self.tool), id(reader))
        with self.device_cache_lock:
            previous = self.device_cache.get(key)
            if previous and time.monotonic() - previous[0] < 1:
                return previous[1]
            rows = self.devices()
            self.device_cache[key] = (time.monotonic(), rows)
            return rows

    def browser_pids(self, path, policy, devices=None):
        rows = [choice for choice in self.cached_browsers() if os.path.normcase(choice.path) == os.path.normcase(path)]
        live_pids = {pid for choice in rows for pid in choice.pids}
        preferred = [int(row['Process ID']) for row in (devices or [])
                     if row.get('Type') == 'Application' and row.get('Device State') in ('Active', 'Inactive')
                     and str(row.get('Process ID', '')).isdigit() and int(row['Process ID']) in live_pids]
        if preferred:
            # Never substitute a parent for a real render/capture process whose query fails.
            # Quiet sessions still need their route before the next conversation starts.
            return list(dict.fromkeys(preferred))
        result = []
        candidates = list(dict.fromkeys(preferred + [pid for choice in rows for pid in choice.pids]))
        for pid in candidates:
            try:
                for flow in ('Render', 'Capture'):
                    for role in range(3):
                        policy.get(pid, flow, role)
                result.append(pid)
                if not preferred:
                    break
            except RuntimeError:
                continue
        if result:
            return [pid for pid in result if pid in preferred] or result[:1]
        if live_pids:
            raise BrowserAudioPending(f'Браузер {Path(path).name}: ожидаем аудиосессию Windows.')
        raise RuntimeError(f'Браузер {Path(path).name} не готов к аудиоподключению. Откройте его окно.')

    @classmethod
    def cached_browsers(cls):
        with cls.browser_cache_lock:
            previous = cls.browser_cache
            if previous and previous[0] is find_browsers and time.monotonic() - previous[1] < 2:
                return previous[2]
            rows = find_browsers()
            cls.browser_cache = (find_browsers, time.monotonic(), rows)
            return rows

    def browser_pid(self, path, policy, devices=None):
        return self.browser_pids(path, policy, devices)[0]

    def is_assigned(self, index):
        with self.lock:
            choice = self.choices[index]
            policy = AudioPolicy()
            try:
                for pid in self.browser_pids(choice.path, policy, self.cached_devices()):
                    for direction in ('Render', 'Capture'):
                        for role in range(3):
                            expected = next((row['new'] for row in reversed(self.assigned)
                                             if row['path'] == choice.path and row['pid'] == pid and row['direction'] == direction and row['role'] == role), None)
                            if expected is None or policy.get(pid, direction, role) != expected:
                                return False
                return True
            except RuntimeError:
                return False
            finally:
                policy.close()

    def assign(self, indices=None):
        with self.lock:
            return self._assign(indices)

    def _assign(self, indices=None):
        if not self.tool.is_file():
            raise RuntimeError('Не найден инструмент аудионастройки. Запустите setup.bat.')
        if not self.session_started and self.state.is_file():
            self.assigned = json.loads(self.state.read_text(encoding='utf-8'))
            self.restore()
        self.session_started = True
        devices = self.cached_devices()
        policy = AudioPolicy()
        try:
            for index, choice in enumerate(self.choices):
                if indices is not None and index not in indices:
                    continue
                pids = self.browser_pids(choice.path, policy, devices)
                names = [('Render', self.channels[index][0], 'e6327cad-dcec-4949-ae8a-991e976a79d2'),
                         ('Capture', self.channels[index][1], '2eef81be-33fa-4800-9670-1cd474972c3f')]
                for direction, name, suffix in names:
                    device = next((r for r in devices if r.get('Type') == 'Device' and r.get('Direction') == direction
                                   and r.get('Name') == name and r.get('Device State') == 'Active'), None)
                    if device is None:
                        raise RuntimeError(f'Устройство {name} недоступно. Перезагрузите ПК после установки драйвера.')
                    target = '\\\\?\\SWD#MMDEVAPI#' + device['Item ID'] + '#{' + suffix + '}'
                    for pid in pids:
                        for role in range(3):
                            current = policy.get(pid, direction, role)
                            existing = next((row for row in reversed(self.assigned) if row['path'] == choice.path and row['pid'] == pid and row['direction'] == direction and row['role'] == role), None)
                            if existing is None or existing['new'] != target:
                                self.assigned.append({'path': choice.path, 'pid': pid, 'direction': direction, 'role': role, 'old': current, 'new': target})
                                self.state.write_text(json.dumps(self.assigned, ensure_ascii=False), encoding='utf-8')
                            if current != target:
                                policy.set(pid, direction, role, target)
                            if policy.get(pid, direction, role) != target:
                                raise RuntimeError(f'Windows не применила аудиомаршрут для {choice.name}.')
            selected_paths = {choice.path for i, choice in enumerate(self.choices) if indices is None or i in indices}
            current_pids = {}
            latest = {(row['path'], row['direction'], row['role']): row for row in self.assigned}
            for row in latest.values():
                if row['path'] not in self.active_paths | selected_paths:
                    continue
                if row['path'] not in current_pids:
                    try:
                        current_pids[row['path']] = self.browser_pids(row['path'], policy, devices)
                    except RuntimeError:
                        if row['path'] in selected_paths:
                            raise
                        current_pids[row['path']] = []
                if any(policy.get(pid, row['direction'], row['role']) != row['new'] for pid in current_pids[row['path']]):
                    raise RuntimeError('Windows объединила аудионастройки этих браузеров. Независимый звук не подключён.')
            self.active_paths.update(selected_paths)
        finally:
            policy.close()

    def restore(self, indices=None):
        with self.lock:
            return self._restore(indices)

    def _restore(self, indices=None):
        selected_paths = {choice.path for i, choice in enumerate(self.choices) if indices is None or i in indices}
        self.active_paths.difference_update(selected_paths)
        if indices is None:
            self.session_started = False
        if not self.assigned:
            return
        pending = []
        try:
            policy = AudioPolicy()
        except RuntimeError:
            logging.getLogger(__name__).error('Не удалось открыть аудионастройки для восстановления.')
            return
        try:
            processes = {}
            for row in reversed(self.assigned):
                if row['path'] not in selected_paths:
                    pending.append(row)
                    continue
                try:
                    if row['path'] not in processes:
                        processes[row['path']] = {pid for choice in self.cached_browsers()
                                                  if os.path.normcase(choice.path) == os.path.normcase(row['path']) for pid in choice.pids}
                    pid = row['pid'] if row['pid'] in processes[row['path']] else self.browser_pid(row['path'], policy)
                    if pid is None:
                        raise RuntimeError('Браузер закрыт; восстановление отложено.')
                    current = policy.get(pid, row['direction'], row['role'])
                    if current == row['new']:
                        policy.set(pid, row['direction'], row['role'], row['old'])
                        if policy.get(pid, row['direction'], row['role']) != row['old']:
                            raise RuntimeError('Не удалось восстановить аудиомаршрут.')
                except Exception:
                    pending.append(row)
        finally:
            policy.close()
        self.assigned = list(reversed(pending))
        if self.assigned:
            self.state.write_text(json.dumps(self.assigned, ensure_ascii=False), encoding='utf-8')
            pending_key = tuple(sorted({row['path'] for row in self.assigned}))
            if pending_key != self.last_pending:
                logging.getLogger(__name__).debug('Восстановление старых аудиомаршрутов отложено.')
                self.last_pending = pending_key
        elif self.state.exists():
            self.state.unlink()
            self.last_pending = None


def private_browser_command(choice, url):
    name = Path(choice.path).name.lower()
    if name == 'opera.exe':
        return [choice.path, '--private', url]
    if name in ('firefox.exe', 'firefox', 'firefox-esr'):
        return [choice.path, '-private-window', url]
    if name == 'msedge.exe':
        return [choice.path, '--inprivate', url]
    return [choice.path, '--incognito', url]


def private_chrome_copies(pair=0):
    import shutil
    source = ROOT / '.tools' / 'chrome-win64'
    if not (source / 'chrome.exe').is_file():
        chrome = next((c for c in find_browsers() if Path(c.path).name.lower() == 'chrome.exe'), None)
        if chrome is None:
            raise RuntimeError('Chrome не найден. Установите Google Chrome.')
        source = Path(chrome.path).parent
    choices = []
    for number in (pair * 2 + 1, pair * 2 + 2):
        target = ROOT / '.tools' / f'private-chrome-{number}'
        ready = target / '.ready'
        if not ready.is_file():
            print(f'- Подготавливаем отдельную копию Chrome {number}...', flush=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
            ready.write_text('ready', encoding='ascii')
        choices.append(BrowserChoice(f'Приватный Chrome {number}', str(target / 'chrome.exe')))
    return tuple(choices)


def installed_chrome_copies(pair=0, *, executable=None, prefix='installed-chrome', label='Google Chrome'):
    import shutil
    if executable is None:
        candidates = [choice for choice in find_browsers() if Path(choice.path).name.lower() == 'chrome.exe'
                      and not Path(choice.path).resolve().is_relative_to(ROOT / '.tools')]
        if not candidates:
            raise RuntimeError('Установленный Google Chrome не найден.')
        executable = candidates[0].path
    source = Path(executable).parent
    stamp = str((source / 'chrome.exe').stat().st_mtime_ns)
    choices = []
    for number in (pair * 2 + 1, pair * 2 + 2):
        target = ROOT / '.tools' / f'{prefix}-{number}'
        ready = target / '.installed-version'
        if not ready.is_file() or ready.read_text(encoding='ascii') != stamp or not (target / 'chrome.exe').is_file():
            print(f'- Подготавливаем {label} {number}...', flush=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
            ready.write_text(stamp, encoding='ascii')
        choices.append(BrowserChoice(f'{label} {number}', str(target / 'chrome.exe')))
    return tuple(choices)


def private_firefox_copies(pair=0):
    if IS_LINUX:
        from linux_backend import firefox_launchers
        return firefox_launchers(ROOT, pair, BrowserChoice)
    import shutil
    import tempfile
    import urllib.request
    source = ROOT / '.tools' / 'firefox'
    if not (source / 'firefox.exe').is_file():
        installed = next((choice for choice in standard_browsers() if Path(choice.path).name.lower() == 'firefox.exe'), None)
        if installed:
            source = Path(installed.path).parent
        else:
            directory = ROOT / '.tools' / 'firefox-download'
            directory.mkdir(parents=True, exist_ok=True)
            installer = directory / 'FirefoxSetup.exe'
            extractor = directory / '7zr.exe'

            def download(url, target):
                partial = target.with_suffix(target.suffix + '.partial')
                with urllib.request.urlopen(url, timeout=60) as response, partial.open('wb') as output:
                    shutil.copyfileobj(response, output)
                partial.replace(target)

            print('- Загружаем официальный Firefox с сайта Mozilla...', flush=True)
            if not installer.is_file():
                download('https://download.mozilla.org/?product=firefox-latest-ssl&os=win64&lang=ru', installer)
            check = "$s=Get-AuthenticodeSignature -LiteralPath $env:NEKTO_BROWSER_FILE; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Mozilla Corporation'){exit 1}"
            powershell = Path(os.getenv('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
            signature_env = dict(os.environ, PSModulePath=str(powershell.parent / 'Modules'), NEKTO_BROWSER_FILE=str(installer))
            subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', check],
                           env=signature_env, check=True,
                           timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            if not extractor.is_file():
                download('https://www.7-zip.org/a/7zr.exe', extractor)
            with tempfile.TemporaryDirectory(prefix='nekto-firefox-') as temporary:
                subprocess.run([str(extractor), 'x', str(installer), '-o' + temporary, '-y'],
                               check=True, timeout=120, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                core = Path(temporary) / 'core'
                if not (core / 'firefox.exe').is_file():
                    raise RuntimeError('В официальном архиве Firefox не найден исполняемый файл.')
                subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', check],
                               env=dict(signature_env, NEKTO_BROWSER_FILE=str(core / 'firefox.exe')), check=True,
                               timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                shutil.copytree(core, source, dirs_exist_ok=True)
            print('[OK] Официальный Firefox подготовлен. Подпись Mozilla проверена.', flush=True)
    stamp = str((source / 'firefox.exe').stat().st_mtime_ns)
    choices = []
    for number in (pair * 2 + 1, pair * 2 + 2):
        target = ROOT / '.tools' / f'private-firefox-{number}'
        ready = target / '.ready'
        if not ready.is_file() or ready.read_text(encoding='ascii') != stamp or not (target / 'firefox.exe').is_file():
            print(f'- Подготавливаем приватный Firefox {number}...', flush=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
            ready.write_text(stamp, encoding='ascii')
        choices.append(BrowserChoice(f'Приватный Firefox {number}', str(target / 'firefox.exe')))
    return tuple(choices)


def choose_chrome_source():
    if IS_LINUX:
        print('- Браузер: установленный Firefox Debian; отдельный профиль для каждого собеседника.', flush=True)
        return private_firefox_copies, True
    print('\n1 — Наши приватные Chrome.\n2 — Копии моего установленного Google Chrome.\n3 — Приватный Firefox.', flush=True)
    while True:
        mode = input('Выберите 1, 2 или 3: ').strip()
        if mode in ('1', '2', '3'):
            return {'1': private_chrome_copies, '2': installed_chrome_copies, '3': private_firefox_copies}[mode], mode != '2'
        print('[ERROR] Выберите 1, 2 или 3.', flush=True)


def playwright_chrome_choices(pair=0, *, executable=None, prefix='installed-chrome', label='Google Chrome', count=2):
    if not IS_LINUX:
        if executable is None:
            return installed_chrome_copies(pair)
        return installed_chrome_copies(pair, executable=executable, prefix=prefix, label=label)
    import shlex
    from linux_backend import chrome_binary
    executable = executable or chrome_binary()
    choices = []
    for number in range(pair * 2 + 1, pair * 2 + 1 + count):
        directory = ROOT / '.tools' / f'{prefix}-{number}'
        directory.mkdir(parents=True, exist_ok=True)
        launcher = directory / 'chrome'
        launcher.write_text('#!/bin/sh\nexec ' + shlex.quote(executable) + ' "$@"\n', encoding='utf-8')
        launcher.chmod(0o700)
        choices.append(BrowserChoice(f'{label} {number}', str(launcher)))
    return tuple(choices)


def extension_chromium_choices(pair=0, *, count=2):
    from browser_ipc import ensure_extension_chromium
    executable = ensure_extension_chromium()
    return playwright_chrome_choices(pair, executable=executable, prefix='sounddlib-chromium', label='Chromium', count=count)


def protected_linux_browser():
    return IS_LINUX and any((ROOT / name).exists() for name in
                            ('browser_egress.cjs', 'browser_egress.py', 'browser-chromium'))


def open_manual_chrome():
    load_dotenv(ROOT / '.env')
    if protected_linux_browser():
        raise RuntimeError('Для запуска с сетевой изоляцией используйте Playwright через bash start.sh.')
    if IS_LINUX:
        from linux_backend import chrome_binary, display_available
        if not display_available():
            raise RuntimeError('Откройте терминал на рабочем столе RDP/VNC и повторите запуск.')
        if os.geteuid() == 0:
            raise RuntimeError('Откройте Chrome из графического сеанса обычного пользователя. Chrome не запускается от root со штатной песочницей.')
        executable = chrome_binary()
    else:
        executable = next((choice.path for choice in standard_browsers()
                           if Path(choice.path).name.lower() == 'chrome.exe'), None)
        if executable is None:
            raise RuntimeError('Установленный Google Chrome не найден.')
    proxy = browser_proxy()
    command = [executable, URL]
    if proxy:
        if not proxy['server'].startswith('socks5://'):
            raise RuntimeError('Для отдельного ручного окна используйте SOCKS5 без авторизации или запустите браузер через основной режим проекта.')
        profile = ROOT / '.tools' / 'manual-chrome-profile'
        profile.mkdir(parents=True, exist_ok=True)
        command[1:1] = ['--user-data-dir=' + str(profile), '--proxy-server=' + proxy['server'],
                        '--proxy-bypass-list=localhost;127.0.0.1;[::1]', '--disable-quic',
                        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp']
    subprocess.Popen(command)
    print('- Страница передана Google Chrome. Поиск и звонки управляются вручную.', flush=True)


def choose_session_mode():
    print('\n1 — Обычные окна: сохраняются настройки профиля.\n2 — Приватная сессия: режим инкогнито.', flush=True)
    while True:
        mode = input('Выберите 1 или 2: ').strip()
        if mode in ('1', '2'):
            return mode == '2'
        print('[ERROR] Выберите 1 или 2.', flush=True)


def choose_audio_mode(source):
    native = ('Виртуальные аудиоканалы: кнопки через Python, без расширения и подмены сайта.'
              if source is private_firefox_copies else 'Без изменений сайта: виртуальные аудиоканалы, поиск вручную.')
    print('\n- ' + native, flush=True)
    return False


class BrowserPage:
    def __init__(self, session, websocket):
        self.session = session
        self.websocket = websocket
        self.pending = {}
        self.notification_tasks = set()
        self.sequence = 0
        self.diagnostic_source = 'browser-control'
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for message in self.websocket:
                if message.type.name != 'TEXT':
                    continue
                data = json.loads(message.data)
                future = self.pending.pop(data.get('id'), None)
                if future and not future.done():
                    if 'error' in data:
                        future.set_exception(RuntimeError('Браузер не выполнил команду.'))
                    else:
                        future.set_result(data.get('result', {}))
        except Exception as exc:
            diagnostic_error('browser.control_reader_error', exc, source=self.diagnostic_source)
            raise
        finally:
            diagnostic_event('browser.control_close', source=self.diagnostic_source,
                             close_code=getattr(self.websocket, 'close_code', None),
                             pending_commands=len(self.pending))
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError('Соединение с вкладкой закрыто.'))
            self.pending.clear()

    async def command(self, method, params=None):
        self.sequence += 1
        number = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[number] = future
        try:
            await self.websocket.send_json({'id': number, 'method': method, 'params': params or {}})
            return await asyncio.wait_for(future, 5)
        except Exception as exc:
            diagnostic_error('browser.control_command_error', exc, source=self.diagnostic_source, method=method)
            raise
        finally:
            self.pending.pop(number, None)

    async def evaluate(self, expression):
        result = await self.command('Runtime.evaluate', {'expression': '(' + expression + ')()' if '=>' in expression else expression, 'returnByValue': True, 'awaitPromise': True})
        if result.get('exceptionDetails'):
            raise RuntimeError('Страница не готова к управлению.')
        return result.get('result', {}).get('value')

    def locator(self, selector):
        return BrowserElements(self, 'Array.from(document.querySelectorAll(' + json.dumps(selector) + '))')

    def get_by_role(self, role, name):
        flags = 'i' if name.flags & re.I else ''
        pattern = 'new RegExp(' + json.dumps(name.pattern) + ',' + json.dumps(flags) + ')'
        return BrowserElements(self, 'Array.from(document.querySelectorAll("button,[role=button],input[type=button],input[type=submit]"))'
                               + '.filter(e=>' + pattern + '.test((e.getAttribute("aria-label")||e.innerText||e.value||"").trim()))')

    async def close(self):
        for task in self.notification_tasks:
            task.cancel()
        await asyncio.gather(*self.notification_tasks, return_exceptions=True)
        await self.websocket.close()
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.session.close()


class BrowserClickUnavailable(RuntimeError):
    pass


class BrowserActionUnconfirmed(RuntimeError):
    pass


async def connect_firefox(session, process, port, label, timeout=180):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    reported = loop.time()
    while True:
        exit_code = process.poll()
        # Firefox's Windows launcher can exit successfully after handing off to its child.
        if exit_code not in (None, 0):
            raise RuntimeError(f'{label}: Firefox завершился при запуске (код {exit_code}). Проверьте, не занят ли профиль другим окном.')
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise RuntimeError(f'{label}: Firefox не подготовил подключение за {timeout:g} секунд. '
                               'Проверьте свободную память и прежние окна этого профиля.')
        try:
            return await asyncio.wait_for(session.ws_connect(f'http://127.0.0.1:{port}/session', max_msg_size=2**22), min(3, remaining))
        except (aiohttp.ClientError, OSError, TimeoutError):
            if loop.time() - reported >= 15:
                print(f'- {label}: Firefox ещё загружается, ожидаем готовности...', flush=True)
                reported = loop.time()
            await asyncio.sleep(min(.5, max(0, deadline - loop.time())))


async def wait_firefox_context(page, *, chrome=False, timeout=90, create_missing=False):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    repair_at = loop.time() + 15
    creation_attempted = False
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise RuntimeError('Firefox не подготовил окно или вкладку. Проверьте свободную память и окно браузера.')
        params = {'moz:scope': 'chrome'} if chrome else {}
        tree = await asyncio.wait_for(page.command('browsingContext.getTree', params), remaining)
        contexts = [item for item in tree.get('contexts', []) if isinstance(item.get('context'), str)
                    and (not chrome or item.get('url') == 'chrome://browser/content/browser.xhtml')]
        if contexts:
            return next((item['context'] for item in contexts if item.get('url') == 'about:blank'), contexts[0]['context'])
        if (create_missing and not chrome and getattr(page, 'chrome_context_id', None)
                and not creation_attempted and loop.time() >= repair_at):
            # Only startup with a confirmed browser window and no content tabs.
            # One ordinary blank tab, never a new session or a repeated create request.
            creation_attempted = True
            try:
                created = await asyncio.wait_for(page.command('browsingContext.create', {'type': 'tab'}),
                                                 max(.1, deadline - loop.time()))
                if isinstance(created.get('context'), str):
                    return created['context']
            except (RuntimeError, TimeoutError):
                # The request may have succeeded without its acknowledgement. Re-read once
                # per polling iteration until the original deadline, without creating again.
                log.debug('Firefox: создание стартовой вкладки не подтверждено.', exc_info=True)
        await asyncio.sleep(min(.5, max(0, deadline - loop.time())))


class FirefoxPage(BrowserPage):
    def __init__(self, session, websocket, receive):
        self.context_id = None
        self.chrome_context_id = None
        self.receive = receive
        self.input_lock = asyncio.Lock()
        self.context_lock = asyncio.Lock()
        self.last_context_repair = -float('inf')
        self.starting = False
        self.diagnostic_requests = {}
        super().__init__(session, websocket)

    def observe_network(self, data):
        method = data.get('method', '')
        params = data.get('params', {})
        request = params.get('request', {})
        if not isinstance(request, dict):
            return
        key = request.get('request')
        if not method.startswith('network.') or not key:
            return
        if method == 'network.beforeRequestSent':
            if len(self.diagnostic_requests) >= 4096:
                self.diagnostic_requests.pop(next(iter(self.diagnostic_requests)))
                diagnostic_event('http.tracking_capacity', source=self.diagnostic_source)
            self.diagnostic_requests[key] = time.monotonic()
        elif method in ('network.responseCompleted', 'network.fetchError'):
            started = self.diagnostic_requests.pop(key, None)
            duration = (time.monotonic() - started) * 1000 if started is not None else None
            response = params.get('response') or {}
            status = response.get('status') if isinstance(response, dict) else None
            if method == 'network.fetchError' or isinstance(status, int) and status >= 400 or duration is not None and duration >= 5000:
                diagnostic_event('http.request_failed' if method == 'network.fetchError' else 'http.error_status' if isinstance(status, int) and status >= 400 else 'http.slow_request',
                                 source=self.diagnostic_source, request=event_id(key), url=safe_url(request.get('url', '')),
                                 method=request.get('method'), status=status, duration_ms=round(duration) if duration is not None else None,
                                 message=params.get('errorText'))

    async def _read(self):
        try:
            async for message in self.websocket:
                if message.type.name != 'TEXT':
                    continue
                data = json.loads(message.data)
                self.observe_network(data)
                if data.get('method') == 'network.beforeRequestSent' and data.get('params', {}).get('isBlocked'):
                    task = asyncio.create_task(self._continue_bidi(data['params']['request']['request']))
                    self.notification_tasks.add(task)
                    task.add_done_callback(self.notification_tasks.discard)
                    continue
                future = self.pending.pop(data.get('id'), None)
                if future and not future.done():
                    if data.get('type') == 'error':
                        future.set_exception(RuntimeError(data.get('message', 'Firefox не выполнил команду.')))
                    else:
                        future.set_result(data.get('result', {}))
        except Exception as exc:
            diagnostic_error('browser.control_reader_error', exc, source=self.diagnostic_source)
            raise
        finally:
            diagnostic_event('browser.control_close', source=self.diagnostic_source,
                             close_code=getattr(self.websocket, 'close_code', None),
                             pending_commands=len(self.pending))
            self.diagnostic_requests.clear()
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError('Соединение с Firefox закрыто.'))
            self.pending.clear()

    async def _continue_bidi(self, request):
        await self.command('network.continueRequest', {'request': request})

    async def command(self, method, params=None):
        if self.websocket.closed:
            raise RuntimeError('Браузер закрыт или соединение с Firefox потеряно.')
        if method == 'Runtime.evaluate':
            value = await self._evaluate(params['expression'], activation=params.get('userGesture', False))
            return {'result': {'value': value}}
        self.sequence += 1
        number = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[number] = future
        try:
            await self.websocket.send_json({'id': number, 'method': method, 'params': params or {}})
            navigation = method in ('browsingContext.navigate', 'browsingContext.reload')
            timeout = (180 if navigation else 60) if self.starting else (65 if navigation else 10)
            return await asyncio.wait_for(future, timeout)
        except Exception as exc:
            diagnostic_error('browser.control_command_error', exc, source=self.diagnostic_source, method=method)
            raise
        finally:
            self.pending.pop(number, None)

    async def recover_context(self, url):
        from urllib.parse import urlsplit
        async with self.context_lock:
            target = urlsplit(url)
            tree = await self.command('browsingContext.getTree', {})
            tabs = [tab for tab in tree['contexts'] if
                    (urlsplit(tab.get('url', '')).netloc.lower(), urlsplit(tab.get('url', '')).path.rstrip('/')) ==
                    (target.netloc.lower(), target.path.rstrip('/'))]
            if any(tab['context'] == self.context_id for tab in tabs):
                return
            if len(tabs) != 1:
                raise RuntimeError('Откройте одну вкладку Nekto.me в этом браузере.')
            self.context_id = tabs[0]['context']

    @staticmethod
    def decode(value):
        kind = value.get('type')
        raw = value.get('value')
        if kind in ('undefined', 'null'):
            return None
        if kind == 'array':
            return [FirefoxPage.decode(item) for item in raw]
        if kind == 'object':
            return {(key if isinstance(key, str) else FirefoxPage.decode(key)): FirefoxPage.decode(item) for key, item in raw}
        return raw

    async def _evaluate(self, expression, *, activation=False):
        result = await self.command('script.evaluate', {
            'expression': expression, 'target': {'context': self.context_id},
            'awaitPromise': True, 'userActivation': activation,
            'serializationOptions': {'maxObjectDepth': 8}})
        if result.get('type') == 'exception':
            raise RuntimeError('Firefox: ' + result.get('exceptionDetails', {}).get('text', 'ошибка страницы'))
        return self.decode(result.get('result', {}))

    async def evaluate(self, expression, *args):
        argument = json.dumps(args[0], ensure_ascii=False) if args else ''
        return await self._evaluate('(' + expression + ')(' + argument + ')' if '=>' in expression else expression)

    async def click_position(self, expression):
        return await self.evaluate('''() => {const e=(''' + expression + ''')[0];
            if(!e || e.disabled || e.getAttribute('aria-disabled')==='true' ||
               !e.getClientRects().length || getComputedStyle(e).visibility==='hidden') return null;
            const r=e.getBoundingClientRect(), w=innerWidth, h=innerHeight;
            if(w<2 || h<2) return null;
            if(r.bottom<=0 || r.top>=h || r.right<=0 || r.left>=w)
                return {scroll:Math.round(r.top-h/2),deltaX:Math.round(r.left-w/2),x:Math.round(w/2),y:Math.round(h/2)};
            const l=Math.max(0,r.left), t=Math.max(0,r.top), right=Math.min(w-1,r.right), bottom=Math.min(h-1,r.bottom);
            for(const [fx,fy] of [[.5,.5],[.25,.5],[.75,.5],[.5,.25],[.5,.75]]){
                const x=Math.round(l+(right-l)*fx), y=Math.round(t+(bottom-t)*fy);
                const hit=document.elementFromPoint(x,y);
                if(hit && (hit===e || e.contains(hit))) return {x,y};
            }
            return null;
        }''')

    async def native_click(self, expression, *, timeout=4000):
        async with self.input_lock:
            await self.command('browsingContext.activate', {'context': self.context_id})
            deadline = asyncio.get_running_loop().time() + min(10, max(.1, timeout / 1000))
            while True:
                position = await self.click_position(expression)
                if position and 'scroll' not in position:
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    raise BrowserClickUnavailable('Кнопка пока недоступна: закройте перекрывающее её окно сайта.')
                if position:
                    await self.command('input.performActions', {'context': self.context_id, 'actions': [{
                        'type': 'wheel', 'id': 'nekto-scroll', 'actions': [{'type': 'scroll', 'x': position['x'], 'y': position['y'],
                        'deltaX': position['deltaX'], 'deltaY': position['scroll'], 'duration': 200, 'origin': 'viewport'}]}]})
                await asyncio.sleep(.15)
            try:
                await self.command('input.performActions', {'context': self.context_id, 'actions': [{
                    'type': 'pointer', 'id': 'nekto-pointer', 'parameters': {'pointerType': 'mouse'},
                    'actions': [{'type': 'pointerMove', 'x': position['x'], 'y': position['y'], 'origin': 'viewport'},
                                {'type': 'pointerDown', 'button': 0}, {'type': 'pointerUp', 'button': 0}]}]})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                raise BrowserActionUnconfirmed('Firefox не подтвердил нажатие; ожидаем состояние сайта.') from exc
            finally:
                try:
                    await self.command('input.releaseActions', {'context': self.context_id})
                except Exception:
                    log.debug('Firefox: освобождение нажатых клавиш отложено.', exc_info=True)
            await asyncio.sleep(.1)

    async def browser_ui(self, expression):
        result = await self.command('script.evaluate', {
            'expression': expression, 'target': {'context': self.chrome_context_id},
            'awaitPromise': False, 'serializationOptions': {'maxObjectDepth': 3}})
        if result.get('type') == 'exception':
            raise RuntimeError('Firefox: не удалось выбрать виртуальный микрофон.')
        return self.decode(result.get('result', {}))

    async def select_microphone(self, name, origin):
        return await self.browser_ui('''(() => {
            const browser = gBrowser.selectedBrowser;
            if (browser.currentURI.prePath !== ''' + json.dumps(origin) + ''') return 'idle';
            const notification = PopupNotifications.getNotification('webRTC-shareDevices', browser);
            if (!notification) return 'idle';
            if (PopupNotifications.panel.state !== 'open') {notification.reshow(); return 'pending';}
            const mic = document.getElementById('webRTC-selectMicrophone');
            const camera = document.getElementById('webRTC-selectCamera');
            const screen = document.getElementById('webRTC-selectWindowOrScreen');
            const speaker = document.getElementById('webRTC-selectSpeaker');
            const menu = document.getElementById('webRTC-selectMicrophone-menulist');
            if (!mic || !camera || !screen || !speaker || !menu || !menu.menupopup) return 'pending';
            if (mic.hidden || !camera.hidden || !screen.hidden || !speaker.hidden) return 'unsupported';
            const item = Array.from(menu.menupopup.children).find(x =>
                x.label === ''' + json.dumps(name) + ''' || x.label.startsWith(''' + json.dumps(name + ' (') + '''));
            if (!item) return 'missing';
            menu.selectedItem = item;
            const panel = document.getElementById('webRTC-shareDevices-notification');
            if (!panel || !panel.button || !panel.checkbox || panel.button.disabled) return 'pending';
            panel.checkbox.checked = false;
            panel.button.click();
            return 'selected';
        })()''')

    async def read_call_status(self):
        return await self.evaluate('''() => {
            const visible=e=>!!e && !!e.getClientRects().length && getComputedStyle(e).visibility!=='hidden' &&
                (!e.checkVisibility || e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}));
            const buttons=Array.from(document.querySelectorAll('button,[role=button]'));
            const enabled=e=>visible(e) && !e.disabled && e.getAttribute('aria-disabled')!=='true';
            const match=pattern=>buttons.some(e=>enabled(e) && pattern.test((e.getAttribute('aria-label')||e.innerText||'').trim()));
            const preference=selector=>{const group=document.querySelector(selector);
                if(!group || !group.querySelector('button')) return null;
                return Array.from(group.querySelectorAll('button.checked')).map(e=>(e.innerText||'').trim()).filter(Boolean);};
            const attention=Array.from(document.querySelectorAll('.banPopup')).some(visible) ||
                /^\\s*(?:БАН|ОГРАНИЧЕНИЕ)\\s*$|IP[-‑–]адреса?[^\\n]{0,70}(?:заблокирован|ограничен)/im.test(document.body?.innerText||'') ? 'Бан' :
                (/^[^\\S\\n]*Пройдите капчу[.!]?[^\\S\\n]*$/im.test(document.body?.innerText||'') ||
                Array.from(document.querySelectorAll('#mask_cap,iframe[src*="/bframe"],iframe[title*="challenge" i]')).some(visible)) ? 'Пройдите капчу' : '';
            const callScreen=Array.from(document.querySelectorAll('.callScreen:not(.callFinished)')).find(visible);
            const callText=callScreen?.innerText||'';
            const connectionPhase=/(?:проблем[а-я]* с (?:интернетом|соединением)|не удалось установить соединение)/i.test(callText)
                ? 'Соединение с собеседником не установлено'
                : /обмен данными с собеседником/i.test(callText) ? 'Обмен данными с собеседником'
                : /ожидани[ея] собеседника|ожидаем собеседника/i.test(callText) ? 'Ожидание собеседника' : '';
            return {attention,connection_phase:connectionPhase,
                searchRoute:/^#\\/searching(?:[/?]|$)/.test(location.hash),
                settingsOpen:visible(document.querySelector('.user-sex')),
                peer_preferences:{age:preference('.peer-age'),gender:preference('.peer-sex')},
                reconnect:Array.from(document.querySelectorAll('.chat-step.connect.error-1 .opened-label,[role="dialog"],.modal,.dialog')).some(e=>
                    visible(e) && /Вас\\s+долго\\s+не\\s+было|слишком\\s+долго\\s+(?:не\\s+были|отсутствовали)|(?:восстановить\\s+(?:связь|соединение)|подключиться\\s+снова)\\s*\\?/i.test(e.innerText||'')),
                finished:visible(document.querySelector('.callScreen.callFinished')),
                connected:!!callScreen,
                start:match(/^(Начать (?:разговор|новый разговор|поиск(?:\\s+собеседника)?)|Новый разговор|Следующий собеседник|Продолжить поиск)$/i) ||
                    Array.from(document.querySelectorAll('#searchCompanyBtn,.callScreen__findBtn')).some(enabled),
                end:match(/^(Завершить(?: разговор| звонок)?|Закончить разговор|Отключиться)$/i),
                searching:visible(document.querySelector('.chat-step.scan')) || match(/^(Остановить поиск|Отменить поиск)$/i) ||
                    Array.from(document.querySelectorAll('.stop-scan-button,.btnNektoLink')).some(e=>enabled(e) && /Остановить поиск|Отменить поиск/i.test(e.innerText||''))};
        }''')


class BrowserElements:
    def __init__(self, page, expression):
        self.page = page
        self.expression = expression

    def or_(self, other):
        return BrowserElements(self.page, 'Array.from(new Set([...(' + self.expression + '),...(' + other.expression + ')]))')

    def filter(self, *, has_text):
        pattern = 'new RegExp(' + json.dumps(has_text.pattern) + ',"i")'
        return BrowserElements(self.page, '(' + self.expression + ').filter(e=>' + pattern + '.test(e.innerText||""))')

    def get_by_role(self, role, name):
        pattern = 'new RegExp(' + json.dumps(name.pattern) + ',"i")'
        return BrowserElements(self.page, '(' + self.expression + ').flatMap(e=>Array.from(e.querySelectorAll("button,[role=button]")))'
                               + '.filter(e=>' + pattern + '.test((e.getAttribute("aria-label")||e.innerText||"").trim()))')

    async def count(self):
        return await self.page.evaluate('() => (' + self.expression + ').length')

    async def all(self):
        return [BrowserElements(self.page, '(' + self.expression + ').slice(' + str(i) + ',' + str(i + 1) + ')') for i in range(await self.count())]

    @property
    def first(self):
        return BrowserElements(self.page, '(' + self.expression + ').slice(0,1)')

    async def is_visible(self):
        return await self.page.evaluate('() => {const e=(' + self.expression + ')[0];return !!e && !!e.getClientRects().length && getComputedStyle(e).visibility!=="hidden" && (!e.checkVisibility || e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))}')

    async def is_clickable(self):
        if hasattr(self.page, 'click_position'):
            return bool(await self.page.click_position(self.expression))
        return await self.page.evaluate('() => {const e=(' + self.expression + ')[0];if(!e) return false;'
                                       'const r=e.getBoundingClientRect();if(r.bottom<=0 || r.top>=innerHeight) return true;'
                                       'const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2;'
                                       'const y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;'
                                       'const hit=document.elementFromPoint(x,y);return !!hit && (hit===e || e.contains(hit))}')

    async def is_enabled(self):
        return await self.page.evaluate('() => {const e=(' + self.expression + ')[0];return !!e && !e.disabled && e.getAttribute("aria-disabled")!=="true"}')

    async def inner_text(self, **kwargs):
        return await self.page.evaluate('() => (' + self.expression + ')[0]?.innerText || ""')

    async def input_value(self):
        return await self.page.evaluate('() => (' + self.expression + ')[0]?.value || ""')

    async def click(self, **kwargs):
        if hasattr(self.page, 'native_click'):
            return await self.page.native_click(self.expression, timeout=kwargs.get('timeout', 4000))
        expression = '(() => {const e=(' + self.expression + ')[0];if(!e || e.disabled || !e.getClientRects().length) throw Error("Button unavailable");e.click();})()'
        result = await self.page.command('Runtime.evaluate', {'expression': expression, 'userGesture': True, 'returnByValue': True})
        if result.get('exceptionDetails'):
            raise RuntimeError('Кнопка сайта больше недоступна.')
        await asyncio.sleep(0.1)


class SiteControls:
    def _automatic_site_actions_allowed(self):
        owner = getattr(self, 'owner_bot', None)
        reason = None
        if owner is not None:
            if getattr(owner, 'stopping', False):
                reason = 'client-stopping'
            elif not getattr(owner, 'control_ready', True):
                reason = 'discord-startup-incomplete'
            elif discord_gateway_offline(owner):
                reason = 'discord-gateway-offline'
            elif getattr(owner, 'empty_voice_protected', lambda: False)():
                reason = 'empty-voice-protection'
        if reason != getattr(self, '_automatic_gate_reason', None):
            self._automatic_gate_reason = reason
            diagnostic_event('client.automatic_gate', source=getattr(self, 'session_label', 'browser'),
                             blocked=reason is not None, reason=reason)
        return reason is None

    def _remember_peer_preferences(self, index, preferences):
        if not isinstance(preferences, dict):
            return
        leg = self.legs[index]
        confirmed = dict(leg.peer_preferences or {})
        for key in ('age', 'gender'):
            value = preferences.get(key)
            # Missing groups during a call must not erase the last confirmed choices.
            if isinstance(value, list) and all(isinstance(label, str) for label in value):
                confirmed[key] = [label.strip()[:80] for label in value[:25] if label.strip()]
        if confirmed:
            leg.peer_preferences = confirmed

    async def _reconnect_dialog(self, page):
        dialogs = page.locator('.chat-step.connect.error-1 .opened-label,[role="dialog"],.modal,.dialog').filter(
            has_text=re.compile(r'Вас\s+долго\s+не\s+было|слишком\s+долго\s+(?:не\s+были|отсутствовали)|'
                                r'(?:восстановить\s+(?:связь|соединение)|подключиться\s+снова)\s*\?', re.I))
        for dialog in await dialogs.all():
            if await dialog.is_visible():
                return dialog
        return None

    async def _wait_search_ready(self, page, timeout):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            if getattr(getattr(page, 'websocket', None), 'closed', False):
                raise RuntimeError('Браузер закрыт или связь потеряна.')
            # Reads can fail while a normal reload replaces the document. Retry only reads.
            try:
                attention = await self._attention(page)
                ready = not attention and not await self._reconnect_dialog(page) and bool(
                    await self._button(page, 'start', clickable=True) or
                    await self._button(page, 'end') or await self._searching(page))
            except RuntimeError:
                attention, ready = '', False
            if attention:
                raise RuntimeError(attention)
            if ready:
                return True
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(.25)

    async def _recover_search_page(self, index):
        """Dismiss only the inactivity prompt; refresh once if its confirmation fails.

        Called with the browser's action lock held. No storage, APIs, or requests are changed.
        """
        page, leg = self.pages[index], self.legs[index]
        dialog = await self._reconnect_dialog(page)
        if not dialog:
            return False
        attention = await self._attention(page)
        if attention:
            raise RuntimeError(attention)
        if leg.settings_editing:
            raise RuntimeError('Сначала подтвердите или отмените настройки этого браузера.')
        attempts = getattr(self, '_site_recovery_at', None)
        if attempts is None:
            attempts = self._site_recovery_at = {}
        previous_page, previous_time = attempts.get(index, (None, -float('inf')))
        if previous_page is page and time.monotonic() - previous_time < 60:
            raise RuntimeError('Страница недавно восстанавливалась. Дождитесь загрузки и повторите поиск через минуту.')
        attempts[index] = (page, time.monotonic())
        recovering = getattr(self, '_site_recovering', None)
        if recovering is None:
            recovering = self._site_recovering = set()
        recovering.add(index)
        leg.state = 'Восстановление связи'
        notify = getattr(self, 'notify_status', lambda: None)
        notify()
        try:
            if dialog:
                # A global "Да" could confirm termination of a different call.
                buttons = dialog.get_by_role('button', name=re.compile(r'^(Да|Подключиться снова|Восстановить(?: связь| соединение)?)$', re.I))
                for button in await buttons.all():
                    if await button.is_visible() and await button.is_enabled():
                        try:
                            await button.click(timeout=4000)
                        except RuntimeError:
                            log.debug('Восстановление связи: нажатие не подтверждено; проверяем страницу.', exc_info=True)
                        if await self._wait_search_ready(page, 15):
                            leg.search_started_at = None
                            leg.search_error = leg.error = ''
                            return True
                        break
            # Reload is the browser equivalent of F5. Never refresh a CAPTCHA or ban.
            attention = await self._attention(page)
            if attention:
                raise RuntimeError(attention)
            if not await self._reconnect_dialog(page) and (
                    await self._button(page, 'end') or await self._searching(page) or
                    await page.evaluate('() => {const e=document.querySelector(".callScreen:not(.callFinished)");return !!e && !!e.getClientRects().length}')):
                return True
            if isinstance(page, FirefoxPage):
                async with page.input_lock:
                    await page.command('browsingContext.reload', {'context': page.context_id, 'wait': 'interactive'})
            elif hasattr(page, 'reload'):
                await page.reload(wait_until='domcontentloaded', timeout=65000)
            else:
                await page.command('Page.reload')
            if not await self._wait_search_ready(page, 60):
                raise RuntimeError('После обновления сайта кнопка поиска не появилась. Проверьте окно браузера.')
            leg.search_started_at = None
            leg.search_error = leg.error = ''
            return True
        finally:
            recovering.discard(index)
            notify()

    async def settings_block_reason(self, index):
        if index >= len(self.pages):
            return 'Окно браузера ещё не готово. Повторите попытку.'
        page = self.pages[index]
        leg = self.legs[index]
        ipc = isinstance(page, IPCPage)
        if ipc and page.websocket.closed:
            return 'Связь с браузером потеряна. Переподключите его.'
        snapshot = await asyncio.wait_for(page.read_call_status(), timeout=2) if ipc else None
        attention = snapshot['attention'] if ipc else await self._attention(page)
        if attention:
            return attention
        auto = any(leg.auto_search for leg in self.legs)
        searching = self.legs[index].search_started_at is not None or (snapshot['searching'] if ipc else await self._searching(page))
        if ipc:
            start, connected, end = (snapshot[key] for key in ('start', 'connected', 'end'))
        else:
            start = await self._button(page, 'start')
            connected = await page.evaluate('() => {const e=document.querySelector(".callScreen:not(.callFinished)");return !!e && !!e.getClientRects().length}')
            end = not searching and await self._button(page, 'end', clickable=False)
        talking = not searching and (end or connected and not start and not leg.settings_editing)
        if talking and auto:
            return 'Идёт разговор и включён автопоиск. Выключите автопоиск и завершите звонок, тогда сможете настроить.'
        if talking:
            return 'Идёт разговор. Завершите звонок, чтобы настроить собеседника.'
        if searching and auto:
            return 'Идёт поиск и включён автопоиск. Выключите автопоиск и остановите поиск, чтобы настроить собеседника.'
        if auto:
            return 'Включён автопоиск. Выключите автопоиск, чтобы настраивать.'
        if searching:
            return 'Идёт поиск. Остановите поиск, чтобы настроить собеседника.'
        return None if ipc else await self._attention(page) or None

    def set_paired_search(self, enabled):
        if enabled and (not self.site_controls or self.browser_count != 2):
            raise RuntimeError('Профиль доступен для двух браузеров с управлением через Python.')
        if enabled and any(leg.waiting_after_captcha for leg in self.legs):
            raise RuntimeError('После капчи запустите поиск вручную.')
        if enabled and any(leg.settings_editing for leg in self.legs):
            raise RuntimeError('Сначала подтвердите или отмените открытые настройки.')
        owner = getattr(self, 'owner_bot', None)
        if enabled and owner and getattr(owner, 'empty_voice_protected', lambda:False)():
            raise RuntimeError('Защита включена: для автопоиска в войсе бота должен быть человек.')
        self.paired_search = bool(enabled)
        self._paired_seen_active = [leg.started_at is not None for leg in self.legs]
        self._paired_restarting = False
        self._paired_next_at = None
        self._paired_failures = 0
        self._paired_start_pending = set()
        if enabled:
            for index in range(self.browser_count):
                self.set_auto_search(index, True)

    async def _update_paired_search(self):
        if not getattr(self, 'paired_search', False):
            return
        if not self._automatic_site_actions_allowed():
            return
        current = [leg.started_at is not None for leg in self.legs]
        previous = getattr(self, '_paired_seen_active', current)
        self._paired_seen_active = current
        if not all(leg.auto_search and leg.enabled for leg in self.legs):
            self._paired_restarting = False
            self._paired_next_at = None
            return
        if any(leg.settings_editing or leg.error or leg.waiting_after_captcha or leg.navigation_busy for leg in self.legs):
            return
        ended = any(was and not active and leg.state in ('Разговор завершён', 'Разговора нет', 'Ожидание звонка')
                    for was, active, leg in zip(previous, current, self.legs))
        if ended:
            self._paired_restarting = True
            self._paired_next_at = time.monotonic() + 4
            self._paired_start_pending = set()
        restarting = getattr(self, '_paired_restarting', False)
        pending = getattr(self, '_paired_start_pending', set())
        if not restarting and any(current) and not pending:
            return
        if not restarting and any(leg.search_started_at is not None for leg in self.legs) and not pending:
            return
        if any(lock.locked() for lock in self.action_locks):
            return
        owner = getattr(self, 'owner_bot', None)
        if owner and owner.operation_lock.locked():
            return
        revision = getattr(self, '_paired_revision', 0)
        now = time.monotonic()
        if not restarting:
            indices = sorted(pending) if pending else range(self.browser_count)
            if not all([await self._button(self.pages[index], 'start') for index in indices]):
                return
            self._paired_next_at = getattr(self, '_paired_next_at', None) or now + 4
        elif getattr(self, '_paired_next_at', None) is None:
            self._paired_next_at = now + 4
        if now < self._paired_next_at:
            return
        try:
            async with self.action_locks[0], self.action_locks[1]:
                if revision != getattr(self, '_paired_revision', 0):
                    return
                if not self.paired_search or not all(leg.auto_search and leg.enabled for leg in self.legs):
                    return
                if not self._automatic_site_actions_allowed():
                    return
                if any(leg.settings_editing for leg in self.legs) or any([await self._attention(page) for page in self.pages]):
                    return
                if restarting:
                    outcomes = await asyncio.gather(*(self._finish_call(page) for page in self.pages), return_exceptions=True)
                    for index, (leg, outcome) in enumerate(zip(self.legs, outcomes)):
                        if isinstance(outcome, BaseException):
                            continue
                        self.router.clear(index)
                        leg.started_at = leg.started_unix = leg.search_started_at = None
                        leg.state = 'Разговор завершён'
                    failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
                    if failures:
                        raise failures[0]
                    self._paired_restarting = False
                    self._paired_seen_active = [False, False]
                    self._paired_next_at = time.monotonic() + 4
                    return
                indices = sorted(pending) if pending else range(self.browser_count)
                if any(self.legs[index].started_at is not None or self.legs[index].search_started_at is not None for index in indices):
                    return
                buttons = [await self._button(self.pages[index], 'start') for index in indices]
                if not all(buttons):
                    return
                async def start(index, button):
                    if not self.legs[index].auto_search or not self._automatic_site_actions_allowed():
                        return
                    await self._start_search(index, button)
                outcomes = await asyncio.gather(*(start(index, button) for index, button in zip(indices, buttons)), return_exceptions=True)
                self._paired_start_pending = {index for index, outcome in zip(indices, outcomes)
                                              if isinstance(outcome, BaseException) and self.legs[index].search_started_at is None}
                failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
                if failures:
                    raise failures[0]
                self._paired_next_at = None
                self._paired_failures = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._paired_failures = getattr(self, '_paired_failures', 0) + 1
            self._paired_next_at = time.monotonic() + min(30, 4 * self._paired_failures)
            if self._paired_failures >= 3 and not isinstance(exc, (BrowserClickUnavailable, BrowserActionUnconfirmed)):
                for leg in self.legs:
                    leg.auto_search = False
                log.error('%s: совместный автопоиск остановлен: %s', self.session_label or 'Firefox', str(exc))

    async def prepare_settings(self, index):
        page = self.pages[index]
        if isinstance(page, IPCPage):
            groups = await page.read_partner_settings()
            if not groups or not groups.get('my_gender'):
                button = page.locator('.callScreen__settingsBtn').first
                if await button.is_visible():
                    try:
                        await button.click(timeout=2000)
                    except BrowserActionUnconfirmed:
                        pass
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        groups = await page.read_partner_settings()
                        if groups and groups.get('my_gender'):
                            break
                        await asyncio.sleep(.1)
            return self._remember_settings_groups(index, groups)
        if not await page.locator('.user-sex').first.is_visible():
            button = page.locator('.callScreen__settingsBtn').first
            if await button.count() and await button.is_visible():
                try:
                    await button.click(timeout=3000)
                except BrowserActionUnconfirmed:
                    # The click was dispatched; confirm the opened menu before reporting a failure.
                    pass
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if await page.locator('.user-sex button').count() and await page.locator('.user-sex').first.is_visible():
                        break
                    await asyncio.sleep(0.1)
        if not await page.locator('.user-sex').first.is_visible():
            raise RuntimeError('Настройки доступны после завершения разговора и остановки поиска.')
        groups = await page.evaluate("() => {\n            const groups={my_gender:'.user-sex',peer_gender:'.peer-sex',my_age:'.user-age',peer_age:'.peer-age'};\n            return Object.fromEntries(Object.entries(groups).map(([key,selector])=>[key,\n                Array.from(document.querySelectorAll(selector+' button')).map(e=>({label:e.innerText.trim(),selected:e.classList.contains('checked'),disabled:e.disabled||e.classList.contains('disabled')}))]));\n        }")
        return self._remember_settings_groups(index, groups)

    def _remember_settings_groups(self, index, groups):
        if not groups or not groups.get('my_gender'):
            raise RuntimeError('Дождитесь загрузки настроек в браузере и повторите нажатие.')
        self.legs[index].settings_groups = groups
        self._remember_peer_preferences(index, {
            'age': [row['label'] for row in groups['peer_age'] if row.get('selected')] if groups.get('peer_age') else None,
            'gender': [row['label'] for row in groups['peer_gender'] if row.get('selected')] if groups.get('peer_gender') else None})
        return groups

    async def apply_settings(self, index, values):
        async with self.action_locks[index]:
            reason = await self.settings_block_reason(index)
            if reason:
                raise RuntimeError(reason)
            await self._apply_settings(index, values)
            return True

    async def _apply_settings(self, index, values):
        await self.prepare_settings(index)
        page = self.pages[index]
        groups = {'my_gender': '.user-sex', 'peer_gender': '.peer-sex', 'my_age': '.user-age', 'peer_age': '.peer-age'}
        for key, selector in groups.items():
            if key != 'my_gender' and values['my_gender'] == ['Некто']:
                continue
            buttons = await page.locator(selector + ' button').all()
            for number, button in enumerate(buttons):
                label = (await button.inner_text()).strip()
                desired = label in values[key]
                checked = await page.evaluate('() => document.querySelectorAll(' + json.dumps(selector + ' button') + ')[' + str(number) + '].classList.contains("checked")')
                if desired != checked and (key == 'peer_age' or desired):
                    disabled = await page.evaluate('() => {const e=document.querySelectorAll(' + json.dumps(selector + ' button') + ')[' + str(number) + '];return e.disabled || e.classList.contains("disabled")}')
                    if disabled:
                        raise RuntimeError('Этот фильтр сейчас недоступен на сайте.')
                    await button.click(timeout=3000)
        actual = await self.prepare_settings(index)
        for key in groups:
            if key != 'my_gender' and values['my_gender'] == ['Некто']:
                continue
            selected = [row['label'] for row in actual[key] if row['selected']]
            if sorted(selected) != sorted(values[key]):
                raise RuntimeError('Сайт не применил настройки. Проверьте окно браузера.')
        self.legs[index].pending_settings = None

    async def _automatic_reconnect(self, index, transport=None):
        if not self._automatic_site_actions_allowed():
            return
        page, leg = self.pages[index], self.legs[index]
        if leg.waiting_after_captcha:
            return
        states = getattr(self, '_reconnect_backoff', None)
        if states is None:
            states = self._reconnect_backoff = {}
        outage = transport.get('outage_id') if transport else 'inactivity'
        state = states.get(index)
        now = time.monotonic()
        if not state or state['page'] is not page or state['outage'] != outage:
            state = states[index] = dict(page=page, outage=outage, attempts=0, due=leg.next_at or now + 4)
        if state.get('exhausted'):
            return
        leg.next_at = state['due']
        if now < state['due'] or not (leg.auto_search or transport) or not leg.enabled or leg.settings_editing:
            return
        if state['attempts'] >= 3:
            state['exhausted'] = True
            leg.auto_search = False
            leg.next_at = None
            leg.search_error = leg.error = 'Связь не восстановлена за 3 попытки. Проверьте страницу вручную.'
            owner = getattr(self, 'owner_bot', None)
            save = getattr(owner, 'save_state', None)
            if save:
                save()
            log.warning('Собеседник %s: автоматическое восстановление остановлено после 3 попыток.', index + 1)
            return
        async with self.action_locks[index]:
            if leg.waiting_after_captcha or not (leg.auto_search or transport) or not leg.enabled or leg.settings_editing:
                return
            if not self._automatic_site_actions_allowed():
                return
            attention = await self._attention(page)
            if attention:
                if attention == 'Пройдите капчу':
                    leg.waiting_after_captcha = True
                return
            state['attempts'] += 1
            state['due'] = time.monotonic() + (4 * 2 ** (state['attempts'] - 1) if transport else 60 * 2 ** (state['attempts'] - 1))
            leg.next_at = state['due']
            worker = getattr(self, 'worker', None)
            if worker:
                worker.event('session.reconnect_attempt', source=getattr(page, 'session', str(index)),
                             attempt=state['attempts'], outage_id=outage, delay_seconds=state['due'] - now)
            try:
                if transport:
                    result = await page.recover_connection(outage)
                    if result in ('busy', 'not-needed'):
                        states.pop(index, None)
                        leg.next_at = None
                        return
                elif await self._recover_search_page(index):
                    states.pop(index, None)
                    leg.next_at = None
                    return
            except Exception as exc:
                log.warning('Собеседник %s: восстановление связи %s/3 не подтверждено (%s).', index + 1,
                            state['attempts'], type(exc).__name__)
                if worker:
                    worker.event('session.reconnect_failed', source=getattr(page, 'session', str(index)),
                                 attempt=state['attempts'], error_type=type(exc).__name__)

    async def _search_timeout_state(self, page):
        reader = getattr(page, 'read_call_status', None)
        if reader:
            state = await asyncio.wait_for(reader(), timeout=2)
            if (not isinstance(state, dict) or not isinstance(state.get('attention'), str)
                    or any(type(state.get(key)) is not bool for key in ('searching', 'connected', 'end'))):
                raise RuntimeError('Браузер вернул неполное состояние поиска.')
            return state['attention'], state['searching'], not state['searching'] and (state['connected'] or state['end'])
        attention = await self._attention(page)
        searching = await self._searching(page)
        connected = bool(await self._button(page, 'end')) if not searching else False
        return attention, searching, connected

    async def _update_call_state(self, page, index, active):
        if index in getattr(self, '_site_recovering', ()):
            return
        leg = self.legs[index]
        set_call_audio = getattr(self, 'set_call_audio', None)
        owner = getattr(self, 'owner_bot', None)
        busy = bool(owner and owner.operation_lock.locked())
        prefix = f'{self.session_label} — ' if self.session_label else ''
        reader = getattr(page, 'read_call_status', None)
        transport = None
        navigation_busy = False
        connection_phase = ''
        if reader:
            snapshot = await asyncio.wait_for(reader(), timeout=2)
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get('attention'), str) or any(type(snapshot.get(key)) is not bool for key in ('finished', 'connected', 'start', 'end', 'searching')):
                raise RuntimeError('Firefox вернул неполное состояние страницы.')
            attention, finished, connected, start, searching, end = (snapshot[key] for key in ('attention', 'finished', 'connected', 'start', 'searching', 'end'))
            reconnect = snapshot.get('reconnect', False)
            transport = snapshot.get('transport')
            if snapshot.get('connection_phase') in (
                    'Ожидание собеседника', 'Обмен данными с собеседником',
                    'Соединение с собеседником не установлено'):
                connection_phase = snapshot['connection_phase']
            navigation_busy = snapshot.get('searchRoute') is True or snapshot.get('settingsOpen') is True
            if type(reconnect) is not bool:
                raise RuntimeError('Firefox вернул неполное состояние восстановления связи.')
            self._remember_peer_preferences(index, snapshot.get('peer_preferences'))
            
            # Handle new CAPTCHA info from snapshot
            captcha_info = snapshot.get('captcha')
            if captcha_info and isinstance(captcha_info, dict):
                # Store CAPTCHA info for UI and logic
                leg.captcha_type = captcha_info.get('type')
                leg.captcha_solved = captcha_info.get('solved', False)
                leg.captcha_checked = captcha_info.get('checked', 0)
                leg.captcha_total = captcha_info.get('total', 0)
                leg.captcha_challenge = captcha_info.get('challenge', False)
                if captcha_info.get('solved') and leg.waiting_after_captcha:
                    # CAPTCHA was solved by auto-click
                    leg.waiting_after_captcha = False
                    leg.captcha_since = None
                    leg.captcha_solved = True
                    self.notify_status()
        else:
            attention = await self._attention(page)
            finished = await page.evaluate('() => {const e=document.querySelector(".callScreen.callFinished");return !!e && !!e.getClientRects().length}')
            connected = await page.evaluate('() => {const e=document.querySelector(".callScreen:not(.callFinished)");return !!e && !!e.getClientRects().length}')
            start = await self._button(page, 'start')
            searching = await self._searching(page)
            end = bool(await self._button(page, 'end'))
            reconnect = bool(await self._reconnect_dialog(page))
        leg.navigation_busy = navigation_busy
        transport_down = isinstance(transport, dict) and transport.get('reconnect_due') is True and not connected and not searching and not end
        restriction = transport.get('restricted') if isinstance(transport, dict) else None
        if restriction and not attention and not connected and not searching and not end:
            attention = restriction
        if (reconnect or transport_down) and not attention and not restriction and not navigation_busy:
            leg.captcha_since = None
            if set_call_audio:
                set_call_audio(index, False)
            leg.error = ''
            leg.state = SEARCH_SITE_DISCONNECTED if leg.waiting_after_captcha else 'Соединение прервано'
            leg.started_at = leg.started_unix = leg.search_started_at = None
            leg.search_seen = False
            leg.retry_skip_unconfirmed = False
            if not leg.waiting_after_captcha and (leg.auto_search or transport_down) and leg.enabled and not busy and not leg.settings_editing and not self.action_locks[index].locked() and self._automatic_site_actions_allowed():
                await self._automatic_reconnect(index, transport if transport_down and not reconnect else None)
            return
        if not reconnect and not transport_down:
            getattr(self, '_reconnect_backoff', {}).pop(index, None)
        now = time.monotonic()
        if attention == CAPTCHA_REQUIRED:
            if leg.captcha_since is None:
                leg.captcha_since = now
        else:
            leg.captcha_since = None
        if attention in ('Бан', CAPTCHA_REQUIRED) or restriction:
            if attention == CAPTCHA_REQUIRED:
                leg.waiting_after_captcha = True
            leg.search_started_at = None
            leg.search_error = ''
            was_auto = tuple(item.auto_search for item in self.legs)
            self.set_auto_search(index, False)
            if was_auto != tuple(item.auto_search for item in self.legs):
                self._manual_transition(index)
                save = getattr(owner, 'save_state', None)
                if save:
                    save()
            
            # Report ban to proxy manager for automatic proxy switching
            if attention == 'Бан' and getattr(self, 'proxy_manager', None):
                # Get ban details from snapshot
                ban_type = getattr(leg, 'ban_type', None)
                ban_evidence = getattr(leg, 'ban_evidence', restriction)
                ban_details = f"Type: {ban_type}, Evidence: {ban_evidence}" if ban_evidence else f"Type: {ban_type}"
                self.proxy_manager.report_ban(index, ban_details)
                # report_ban triggers _switch_proxy_for_browser(reason='ban') which
                # regenerates the fingerprint and calls auto_restart_callback
                # (_on_proxy_restart) to reopen the browser with new proxy+identity.
        active = not attention and not finished and not searching and not start and (connected or active or end)
        if leg.settings_editing and not end:
            active = False
        if set_call_audio:
            set_call_audio(index, bool(active))
        if active or searching or attention:
            leg.finished_at = None
        elif not leg.settings_editing and leg.finished_at is None and (finished or leg.started_at is not None):
            leg.finished_at = now
        idle_state = ('Разговор завершён' if leg.finished_at is not None and now - leg.finished_at < 3 else
                      'Разговора нет' if leg.finished_at is not None else 'Ожидание звонка')
        if not attention and (active or searching):
            leg.waiting_after_captcha = False
        if leg.waiting_after_captcha and not active:
            idle_state = SEARCH_AFTER_CAPTCHA if start else 'Ожидание готовности сайта после капчи'
        if active or attention:
            leg.search_started_at = None
            leg.search_seen = False
            leg.retry_skip_unconfirmed = False
        if active:
            leg.waiting_after_captcha = False
            if leg.settings_editing:
                leg.settings_editing = False
                leg.settings_revision += 1
            leg.search_error = ''
        elif searching and not restriction and not leg.search_error:
            leg.search_started_at = leg.search_started_at or now
            leg.search_seen = True
            leg.retry_skip_unconfirmed = False
        elif leg.search_seen and start and not (attention or restriction or navigation_busy or connected or end or busy
                                                or self.action_locks[index].locked()):
            leg.search_started_at = None
            leg.search_seen = False
            leg.next_at = None
        if not attention and not restriction and leg.search_started_at is not None and now - leg.search_started_at >= (60 if searching else 30):
            if not busy and not self.action_locks[index].locked() and self._automatic_site_actions_allowed():
                async with self.action_locks[index]:
                    if (leg.settings_editing or owner and owner.operation_lock.locked()
                            or not self._automatic_site_actions_allowed()):
                        return
                    current_attention, current_searching, current_connected = await self._search_timeout_state(page)
                    if current_attention or current_connected:
                        return
                    if (leg.search_started_at is None
                            or time.monotonic() - leg.search_started_at < (60 if current_searching else 30)):
                        return
                    if (leg.retry_skip_unconfirmed and leg.auto_search and not current_searching and start
                            and not navigation_busy and await self._button(page, 'start', clickable=True)):
                        leg.retry_skip_unconfirmed = False
                        leg.search_started_at = None
                        leg.search_seen = False
                        self._resume_after_skip(index)
                        leg.state = 'Автопоиск: ожидаем запуска'
                        return
                    cancelled = False
                    cancel_error = ''
                    if current_searching:
                        cancel = await self._button(page, 'cancel')
                        if cancel:
                            try:
                                try:
                                    await cancel.click(timeout=4000)
                                except BrowserActionUnconfirmed:
                                    pass
                                for attempt in range(6):
                                    current_attention, current_searching, current_connected = await self._search_timeout_state(page)
                                    if current_attention or current_connected:
                                        return
                                    if not current_searching:
                                        cancelled = True
                                        break
                                    if attempt < 5:
                                        await asyncio.sleep(.2)
                            except Exception as exc:
                                cancel_error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    was_auto = tuple(item.auto_search for item in self.legs)
                    self.set_auto_search(index, False)
                    self._manual_transition(index)
                    leg.search_started_at = None
                    leg.search_error = ('Остановите поиск вручную: ' + cancel_error if cancel_error else
                                        'Поиск остановлен: сайт не нашёл собеседника за 1 минуту.' if cancelled else
                                        'Поиск не завершился. Проверьте сайт и запустите поиск вручную.')
                    if was_auto != tuple(item.auto_search for item in self.legs):
                        save = getattr(owner, 'save_state', None)
                        if save:
                            save()
                    diagnostic_event('client.search_timeout', source=f'{self.session_label or "browser"}/browser-{index+1}',
                                     cancel_confirmed=cancelled, searching=current_searching, message=leg.search_error)
        if not active and not searching and leg.search_started_at is not None and not leg.search_error:
            idle_state = SEARCH_CONFIRMING
        leg.error = attention or leg.search_error
        leg.state = attention or ((connection_phase or 'В разговоре') if active else 'Поиск затянулся' if searching and leg.search_error else 'Поиск' if searching else 'Настройка' if leg.settings_editing else idle_state)
        if active:
            leg.next_at = None
        if active and not connection_phase:
            leg.started_at = leg.started_at or now
            leg.started_unix = leg.started_unix or int(time.time())
        else:
            leg.started_at = None
            leg.started_unix = None
        idle = (not active and not attention and not searching and not leg.search_error
                and not leg.waiting_after_captcha and not navigation_busy and leg.search_started_at is None and start)
        if (leg.auto_search and leg.enabled and not active and not attention and not searching
                and not leg.search_error and not leg.settings_editing and not leg.waiting_after_captcha
                and leg.search_started_at is None and not getattr(self, 'paired_search', False)
                and (leg.finished_at is None or now - leg.finished_at >= 3)):
            leg.state = 'Автопоиск: ожидаем запуска' if idle else 'Автопоиск: ожидаем готовности сайта'
        if leg.auto_search and leg.enabled and idle and not busy and not getattr(self, 'paired_search', False) and not leg.settings_editing and not self.action_locks[index].locked() and self._automatic_site_actions_allowed():
            leg.next_at = leg.next_at or time.monotonic() + 4
            if time.monotonic() >= leg.next_at:
                leg.next_at = None
                try:
                    async with self.action_locks[index]:
                        # Recheck after acquiring the lock; never end a new call for auto search.
                        if not leg.auto_search or not leg.enabled or leg.settings_editing or leg.search_started_at is not None:
                            return
                        if isinstance(page, IPCPage):
                            fresh = await asyncio.wait_for(page.read_call_status(), timeout=2)
                            fresh_transport = fresh.get('transport') or {}
                            if (not fresh['start'] or fresh['attention'] or fresh['searching'] or fresh['end']
                                    or (fresh['connected'] and not fresh['finished']) or fresh.get('reconnect')
                                    or fresh.get('searchRoute') or fresh.get('settingsOpen')
                                    or fresh_transport.get('reconnect_due') or fresh_transport.get('restricted')):
                                return
                        elif await self._attention(page) or await self._searching(page) or leg.search_started_at is not None:
                            return
                        button = await self._button(page, 'start')
                        if not button:
                            return
                        if not leg.auto_search or not self._automatic_site_actions_allowed():
                            return
                        await self._start_search(index, button)
                        leg.auto_failures = 0
                        leg.state = 'Поиск'
                        leg.next_at = time.monotonic() + 5
                except Exception as exc:
                    leg.auto_failures += 1
                    if leg.auto_failures < 3 or isinstance(exc, (BrowserClickUnavailable, BrowserActionUnconfirmed)):
                        leg.next_at = time.monotonic() + min(30, 4 * leg.auto_failures)
                    else:
                        leg.auto_search = False
                        leg.next_at = None
                        leg.search_error = str(exc) if isinstance(exc, RuntimeError) else 'Поиск не запущен. Проверьте окно браузера.'
                        leg.error = leg.search_error
                        log.error('%s — собеседник %s: автопоиск остановлен: %s', prefix.rstrip(' — ') or 'Firefox', index + 1, leg.search_error)
        elif not idle or not leg.auto_search or not leg.enabled:
            leg.next_at = None

    async def _attention(self, page):
        if isinstance(page, IPCPage):
            return (await asyncio.wait_for(page.read_call_status(), timeout=2))['attention']
        for restriction in await page.locator('.banPopup').all():
            if await restriction.is_visible():
                return 'Бан'
        body = await page.locator('body').inner_text(timeout=2000)
        if re.search(r'(?im)^\s*(?:БАН|ОГРАНИЧЕНИЕ)\s*$|IP[-‑–]адреса?[^\n]{0,70}(?:заблокирован|ограничен)', body):
            return 'Бан'
        if re.search(r'(?im)^[^\S\n]*Пройдите капчу[.!]?[^\S\n]*$', body):
            return CAPTCHA_REQUIRED
        for overlay in await page.locator('#mask_cap').all():
            if await overlay.is_visible():
                return 'Пройдите капчу'
        for frame in await page.locator('iframe[src*="/bframe"], iframe[title*="challenge" i]').all():
            if await frame.is_visible():
                return 'Пройдите капчу'
        return ''

    async def _button(self, page, action, *, clickable=False):
        patterns = {
            'start': r'^(Начать (?:разговор|новый разговор|поиск(?:\s+собеседника)?)|Новый разговор|Следующий собеседник|Продолжить поиск)$',
            'end': r'^(Завершить(?: разговор| звонок)?|Закончить разговор|Отключиться)$',
            'cancel': r'^(Остановить поиск|Отменить поиск)$',
        }
        candidates = page.get_by_role('button', name=re.compile(patterns[action], re.I))
        if action == 'start':
            candidates = candidates.or_(page.locator('#searchCompanyBtn, .callScreen__findBtn'))
        elif action == 'cancel':
            candidates = candidates.or_(page.locator('.stop-scan-button, .btnNektoLink').filter(has_text=re.compile(r'Остановить поиск|Отменить поиск', re.I)))
        for button in await candidates.all():
            if await button.is_visible() and await button.is_enabled() and (not clickable or not isinstance(button, BrowserElements) or await button.is_clickable()):
                return button
        return None

    async def _searching(self, page):
        return bool(await page.evaluate('() => {const e=document.querySelector(".chat-step.scan");return !!e && !!e.getClientRects().length}')) or bool(await self._button(page, 'cancel'))

    async def _start_search(self, index, button):
        leg = self.legs[index]
        diagnostic_event('client.site_action', source=f'bot-{getattr(getattr(self,"owner_bot",None),"slot","?")}/browser-{index+1}',
                         action='search', auto_search=leg.auto_search, paired=bool(getattr(self,'paired_search',False)))
        leg.search_started_at = time.monotonic()
        leg.search_seen = False
        leg.retry_skip_unconfirmed = False
        recovered_page, recovered_at = getattr(self, '_site_recovery_at', {}).get(index, (None, -float('inf')))
        # Slow PCs may still restore layout/scroll position after the recovery reload.
        pages = getattr(self, 'pages', ())
        timeout = 8000 if index < len(pages) and recovered_page is pages[index] and time.monotonic() - recovered_at < 60 else 4000
        try:
            await button.click(timeout=timeout)
        except BrowserActionUnconfirmed:
            # A dispatched click may have succeeded. Never send another search until the site responds.
            raise
        except BaseException:
            leg.search_started_at = None
            raise
        leg.waiting_after_captcha = False
        leg.state = 'Поиск'

    def _manual_transition(self, index):
        if not getattr(self, 'paired_search', False):
            return
        self._paired_revision = getattr(self, '_paired_revision', 0) + 1
        self._paired_restarting = False
        self._paired_next_at = None
        self._paired_start_pending = set()
        seen = list(getattr(self, '_paired_seen_active', [leg.started_at is not None for leg in self.legs]))
        seen[index] = False
        self._paired_seen_active = seen

    def _stop_call_audio(self, page):
        set_call_audio = getattr(self, 'set_call_audio', None)
        if set_call_audio:
            for index, current in enumerate(self.pages):
                if current is page:
                    set_call_audio(index, False)
                    break

    async def _finish_call(self, page):
        attention = await self._attention(page)
        if attention:
            raise RuntimeError(attention)
        button = await self._button(page, 'end') or await self._button(page, 'cancel')
        if not button:
            connected = await page.evaluate('() => {const e=document.querySelector(".callScreen:not(.callFinished)");return !!e && !!e.getClientRects().length}')
            if connected:
                raise BrowserClickUnavailable('Завершение разговора пока недоступно. Дождитесь кнопки сайта.')
            self._stop_call_audio(page)
            return
        diagnostic_event('client.site_action', source=f'{getattr(self,"session_label","browser")}/finish', action='end-or-cancel')
        try:
            await button.click(timeout=4000)
        except BrowserActionUnconfirmed:
            pass
        confirmed = False
        deadline = asyncio.get_running_loop().time() + 5
        while True:
            if isinstance(page, IPCPage):
                snapshot = await asyncio.wait_for(page.read_call_status(), timeout=2)
                if snapshot['attention']:
                    raise RuntimeError(snapshot['attention'])
                ended = not snapshot['end'] and not snapshot['searching'] and (not snapshot['connected'] or snapshot['start'])
            else:
                attention = await self._attention(page)
                if attention:
                    raise RuntimeError(attention)
                ended = False
                if not await self._button(page, 'end') and not await self._searching(page):
                    connected = await page.evaluate('() => {const e=document.querySelector(".callScreen:not(.callFinished)");return !!e && !!e.getClientRects().length}')
                    ended = not connected or bool(await self._button(page, 'start'))
            if ended:
                self._stop_call_audio(page)
                return
            if not confirmed:
                dialogs = page.locator('[role="dialog"], .modal, .dialog').filter(has_text=re.compile(r'заверш|законч|прервать', re.I))
                confirmations = []
                for dialog in await dialogs.all():
                    if await dialog.is_visible():
                        yes = dialog.get_by_role('button', name=re.compile(r'^(Да|Завершить|Завершить разговор)$', re.I))
                        if await yes.count() and await yes.first.is_visible():
                            confirmations.append(yes.first)
                if confirmations:
                    confirmed = True
                    try:
                        await confirmations[0].click(timeout=4000)
                    except BrowserActionUnconfirmed:
                        pass
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError('Сайт не подтвердил завершение разговора. Новый поиск не запущен.')
            await asyncio.sleep(.15)

    async def find_partner(self, index):
        async with self.action_locks[index]:
            page = self.pages[index]
            attention = await self._attention(page)
            if attention:
                raise RuntimeError(attention)
            if not self.legs[index].settings_editing:
                await self._recover_search_page(index)
            if await self._button(page, 'end') or await self._searching(page) or self.legs[index].search_started_at is not None:
                return
            await self._next_partner_locked(index)

    async def next_partner(self, index):
        async with self.action_locks[index]:
            try:
                await self._next_partner_locked(index)
            except BrowserActionUnconfirmed:
                leg = self.legs[index]
                leg.retry_skip_unconfirmed = leg.auto_search and leg.search_started_at is not None
                raise
            except (BrowserClickUnavailable, TimeoutError):
                self._resume_after_skip(index)
                raise

    def _resume_after_skip(self, index):
        leg = self.legs[index]
        if not leg.auto_search or not leg.enabled or leg.search_started_at is not None or leg.started_at is not None:
            return
        leg.next_at = None
        if getattr(self, 'paired_search', False):
            self._paired_start_pending = getattr(self, '_paired_start_pending', set()) | {index}
            self._paired_next_at = time.monotonic() + 4

    async def _next_partner_locked(self, index):
        if self.legs[index].settings_editing:
            raise RuntimeError('Сначала подтвердите или отмените настройки этого браузера.')
        page = self.pages[index]
        attention = await self._attention(page)
        if attention:
            raise RuntimeError(attention)
        await self._recover_search_page(index)
        finishing = bool(await self._button(page, 'end') or await self._button(page, 'cancel'))
        await self._finish_call(page)
        self._manual_transition(index)
        self.router.clear(index)
        self.legs[index].started_at = None
        self.legs[index].started_unix = None
        self.legs[index].next_at = None
        self.legs[index].search_started_at = None
        self.legs[index].search_seen = False
        self.legs[index].search_error = ''
        self.legs[index].auto_failures = 0
        if finishing:
            await asyncio.sleep(3)
        for attempt in range(40):
            attention = await self._attention(page)
            if attention:
                raise RuntimeError(attention)
            if await self._searching(page) or await self._button(page, 'end'):
                return
            button = await self._button(page, 'start')
            if button:
                if self.legs[index].pending_settings:
                    await self._apply_settings(index, self.legs[index].pending_settings)
                    button = await self._button(page, 'start')
                    if not button:
                        continue
                await self._start_search(index, button)
                return
            if attempt == 19:
                await self._recover_search_page(index)
            await asyncio.sleep(0.25)
        raise BrowserClickUnavailable('Кнопка поиска на сайте не найдена. Проверьте окно браузера.')

    async def disconnect_partner(self, index):
        self.set_auto_search(index, False)
        async with self.action_locks[index]:
            self.legs[index].settings_editing = False
            self.legs[index].settings_revision += 1
            await self._finish_call(self.pages[index])
            self._manual_transition(index)
            self.router.clear(index)
            self.legs[index].started_at = None
            self.legs[index].started_unix = None
            self.legs[index].state = 'ожидание звонка'
            self.legs[index].search_started_at = None
            self.legs[index].search_error = ''

    def set_auto_search(self, index, enabled):
        getattr(self, '_reconnect_backoff', {}).pop(index, None)
        if enabled and any(leg.settings_editing for leg in self.legs):
            raise RuntimeError('Сначала подтвердите или отмените открытые настройки.')
        owner = getattr(self, 'owner_bot', None)
        if enabled and owner and getattr(owner, 'empty_voice_protected', lambda:False)():
            raise RuntimeError('Защита включена: для автопоиска в войсе бота должен быть человек.')
        if not enabled and getattr(self, 'paired_search', False):
            for leg in self.legs:
                leg.auto_search = False
                leg.next_at = None
            self._paired_restarting = False
            self._paired_next_at = None
            self._paired_start_pending = set()
            return
        self.legs[index].auto_search = bool(enabled)
        self.legs[index].next_at = None
        self.legs[index].auto_failures = 0
        if enabled:
            self.legs[index].search_error = ''


async def wait_for_browser_enter(prompt):
    if IS_LINUX:
        from linux_backend import terminal_input
        await terminal_input(prompt)
        return
    if os.name != 'nt' or not sys.stdin.isatty():
        await asyncio.to_thread(input, prompt)
        return
    import msvcrt
    while msvcrt.kbhit():
        if msvcrt.getwch() == '\x03':
            raise asyncio.CancelledError
    print(prompt, end='', flush=True)
    while True:
        if msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in ('\r', '\n'):
                print('', flush=True)
                return
            if key == '\x03':
                raise asyncio.CancelledError
            if key == '\x1a':
                raise EOFError('Ввод в CMD закрыт.')
        await asyncio.sleep(0.05)


class BrowserLaunchSequence:
    delay_seconds = 5

    def __init__(self):
        self.mode = os.getenv('KAPITOSHKA_BROWSER_STARTUP', 'automatic').strip().lower()
        if self.mode not in ('automatic', 'step'):
            raise RuntimeError('KAPITOSHKA_BROWSER_STARTUP: укажите automatic или step.')
        self.ready_at = None
        self.started_count = 0
        self.waiting = False

    async def wait(self, *, interactive=True):
        if self.ready_at is None:
            return
        if interactive and self.mode == 'step':
            self.waiting = True
            try:
                await wait_for_browser_enter(f'- Браузер {self.started_count} готов. Нажмите Enter для запуска браузера {self.started_count + 1}... ')
            finally:
                self.waiting = False
        remaining = self.delay_seconds - (time.monotonic() - self.ready_at)
        if remaining > 0:
            await asyncio.sleep(remaining)

    def ready(self):
        self.ready_at = time.monotonic()
        self.started_count += 1


def clean_firefox_site_data(profile):
    import shutil
    import sqlite3
    from contextlib import closing
    base = (ROOT / '.tools' / 'private-profiles').resolve()
    profile = Path(profile).resolve()
    if not base.is_relative_to(ROOT.resolve()) or profile.parent != base or not re.fullmatch(r'private-firefox-\d+(?:-native)?', profile.name):
        raise RuntimeError('Очистка разрешена только для профилей Firefox этого проекта.')
    handle = None
    lock_file = profile / 'parent.lock'
    if os.name == 'nt' and lock_file.exists():
        api = ctypes.windll.kernel32
        api.CreateFileW.restype = ctypes.c_void_p
        api.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        handle = api.CreateFileW(str(lock_file), 0xC0000000, 0, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise RuntimeError('Перед очисткой закройте окно Firefox этого профиля. Данные работающего браузера не изменены.')
    try:
        for name, table, column, pattern in (
            ('cookies.sqlite', 'moz_cookies', 'host', '%.nekto.me'),
            ('webappsstore.sqlite', 'webappsstore2', 'originKey', 'em.otken.%'),
        ):
            database = profile / name
            if not database.is_file():
                continue
            if database.resolve().parent != profile:
                raise RuntimeError('Недопустимый путь базы данных Firefox.')
            with closing(sqlite3.connect(database, timeout=2)) as connection:
                columns = {row[1] for row in connection.execute(f'PRAGMA table_info({table})')}
                if column in columns:
                    with connection:
                        connection.execute(f'DELETE FROM {table} WHERE {column} = ? OR {column} LIKE ?', ('nekto.me', pattern))
        targets = [profile / name for name in ('cache2', 'startupCache', 'shader-cache', 'sessionstore-backups', 'sessionstore.jsonlz4')]
        storage = profile / 'storage' / 'default'
        if storage.is_dir():
            for directory in storage.iterdir():
                origin = directory.name.split('^', 1)[0].split('+', 3)
                if len(origin) >= 4:
                    host = origin[3].split('+', 1)[0].lower()
                    if host == 'nekto.me' or host.endswith('.nekto.me'):
                        targets.append(directory)
        for target in targets:
            if not target.exists():
                continue
            resolved = target.resolve()
            if not resolved.is_relative_to(profile) or resolved == profile or target.is_symlink() or target.is_junction():
                raise RuntimeError('Недопустимый путь данных Firefox; очистка остановлена.')
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
    finally:
        if handle and handle != ctypes.c_void_p(-1).value:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))


class BridgeManager:
    site_controls = False
    requires_audio_route = False

    def __init__(self, choices, *, open_sites=True, private=False, separate_profiles=False, browser_controls=None, browser_count=2):
        if browser_controls:
            raise ValueError('Управление страницей отключено; используется только системный аудиомост.')
        self.launch_sequence = BrowserLaunchSequence()
        self.choices = choices
        self.open_sites = open_sites
        self.private = private
        self.separate_profiles = separate_profiles
        self.profiles = {}
        self.cleaned_profiles = set()
        self.pages = []
        self.site_controls = False
        self.page_audio = False
        self.action_locks = [asyncio.Lock() for _ in range(browser_count)]
        self.button_deadlines = {}
        self.opened = False
        self.browser_count = browser_count
        self.legs = [Leg() for _ in range(browser_count)]
        self.router = AudioRouter(jitter_frames=4 if IS_LINUX else 2, discord_jitter_frames=4, channels=browser_count)
        self.router.recording_leg_mask = self.recording_leg_mask
        self.router.recording_call_active = lambda: any(self.recording_leg_mask())
        self.mixer = SystemMixer()
        self.routes = WindowsAudioRoutes(choices)
        if IS_LINUX:
            from linux_backend import LinuxAudioRoutes, LinuxMixer
            self.mixer = LinuxMixer(ROOT, 1, SampleQueue, count=browser_count)
            self.routes = LinuxAudioRoutes(choices)
            self.routes.mixer = self.mixer
            self.routes.channels = self.mixer.channels
        self.running = False
        self.monitor = True
        self.microphone = True
        self.last_error = ''
        self.routed = [False] * browser_count
        self.microphones_configured = False
        self.audio_ready = False
        self.audio_lock = asyncio.Lock()
        self.route_lock = asyncio.Lock()
        self.tasks = []
        self.lifecycle_lock = asyncio.Lock()
        self.capacity_pool = None
        self.owned_browsers = []
        self.session_label = ''

    def audio_source(self):
        return MonitorSource(self.router)

    def recording_leg_mask(self):
        now = time.monotonic()
        checked = getattr(self, '_status_checked', None)
        return tuple(self.running and self.site_controls and index < self.browser_count and
                     leg.enabled and leg.started_at is not None and leg.state == 'В разговоре' and
                     not leg.error and not leg.settings_editing and
                     (checked is None or index < len(checked) and now - checked[index] < 3) and
                     index < len(self.pages) and not getattr(getattr(self.pages[index], 'websocket', None), 'closed', False)
                     for index, leg in enumerate(self.legs))

    def feed_discord(self, user_id, pcm):
        self.router.feed_discord(user_id, pcm)

    def set_monitor(self, enabled):
        self.monitor = bool(enabled)
        self.router.monitor_enabled = self.monitor

    def set_microphone(self, enabled):
        self.microphone = bool(enabled)
        with self.router.lock:
            self.router.discord_enabled = self.microphone
            self.router.members.clear()

    def browser_ready(self, choice):
        if IS_LINUX:
            return self.routes.browser_ready(choice)
        policy = AudioPolicy()
        try:
            self.routes.browser_pid(choice.path, policy, self.routes.cached_devices())
            return True
        except RuntimeError:
            return False
        finally:
            policy.close()

    def browser_open(self, choice):
        return any(c.pids for c in find_browsers() if os.path.normcase(c.path) == os.path.normcase(choice.path))

    def browser_window_open(self, choice):
        pids = {pid for browser in find_browsers() if os.path.normcase(browser.path) == os.path.normcase(choice.path) for pid in browser.pids}
        if not pids:
            return False
        user32 = ctypes.windll.user32
        found = False
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def check(hwnd, _):
            nonlocal found
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                found = True
                return False
            return True

        user32.EnumWindows(callback_type(check), None)
        return found

    def browser_command(self, choice, url):
        proxy = browser_proxy()
        command = private_browser_command(choice, url) if self.private else [choice.path, url]
        if self.separate_profiles or proxy:
            profile_name = Path(choice.path).parent.name.replace('installed-chrome-', 'private-chrome-')
            if not self.page_audio:
                profile_name += '-native'
            profile = ROOT / '.tools' / 'private-profiles' / profile_name
            profile.mkdir(parents=True, exist_ok=True)
            self.profiles[choice.path] = profile
            if Path(choice.path).name.lower() in ('firefox.exe', 'firefox', 'firefox-esr'):
                if self.page_audio and profile not in self.cleaned_profiles:
                    print(f'- Очищаем данные Nekto.me и кэш: {choice.name}...', flush=True)
                    clean_firefox_site_data(profile)
                    self.cleaned_profiles.add(profile)
                    print('[OK] Очистка завершена. Закладки и пароли сохранены.', flush=True)
                command[1:1] = ['-no-remote', '-profile', str(profile)]
                configure_firefox(profile, proxy)
            else:
                command.insert(1, '--user-data-dir=' + str(profile))
        if proxy and Path(choice.path).name.lower() not in ('firefox.exe', 'firefox', 'firefox-esr'):
            command[1:1] = ['--proxy-server=' + proxy['server'], '--proxy-bypass-list=localhost;127.0.0.1;[::1]', '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp']
        return command

    async def prepare_settings(self, index):
        raise RuntimeError('Настройки собеседников меняются вручную в браузере.')

    async def apply_settings(self, index, values):
        raise RuntimeError('Настройки собеседников меняются вручную в браузере.')

    async def launch_browser(self, index, choice):
        command = await asyncio.to_thread(self.browser_command, choice, URL)
        self.owned_browsers.append(subprocess.Popen(command))

    async def start(self):
        async with self.lifecycle_lock:
            if self.running:
                return
            if self.capacity_pool:
                await self.capacity_pool.acquire(self)
            try:
                for index, choice in enumerate(self.choices):
                    if self.open_sites and not self.opened:
                        await self.launch_sequence.wait()
                        print(f'- Открываем Nekto.me: {choice.name}...', flush=True)
                        await self.launch_browser(index, choice)
                    elif not await asyncio.to_thread(self.browser_open, choice):
                        raise RuntimeError(f'{choice.name} закрыт. Откройте браузер перед подключением.')
                    for attempt in range(360):
                        await asyncio.sleep(0.5)
                        if await asyncio.to_thread(self.browser_window_open, choice):
                            break
                    else:
                        raise RuntimeError(f'{choice.name}: окно браузера не открылось. Следующий браузер не запускается.')
                    self.launch_sequence.ready()
                    print(f'[OK] {choice.name} запущен. Сайт: Nekto.me.', flush=True)
                self.opened = True
                self.routed = [False] * len(self.legs)
                self.running = True
                for index, leg in enumerate(self.legs):
                    leg.auto_search = False
                    leg.started_at = None
                    leg.started_unix = None
                    leg.state = 'ожидание аудиоустройства'
                await self._connect_native_audio()
                self.tasks = [asyncio.create_task(self._pump()), asyncio.create_task(self._watch()), asyncio.create_task(self._route_audio())]
            except BaseException:
                await self._close()
                raise

    async def stop(self):
        async with self.lifecycle_lock:
            await self._close()

    async def _connect_native_audio(self):
        async with self.audio_lock:
            if self.audio_ready and getattr(self.mixer, 'registered', True) and not self.mixer.error and time.monotonic() - self.mixer.last_frame < 2:
                return True
            if self.audio_ready:
                self.audio_ready = False
                await asyncio.to_thread(self.mixer.close)
                self.router.clear()
                for sound_filter in getattr(self, 'notification_filters', ()):
                    if sound_filter:
                        await asyncio.to_thread(sound_filter.reset)
            try:
                await self.mixer.start()
            except Exception as exc:
                detail = str(exc) if isinstance(exc, RuntimeError) else f'Аудиомикшер недоступен ({type(exc).__name__}).'
                if self.last_error != detail:
                    suffix = 'Браузеры остаются открыты.' if self.owned_browsers or self.pages else 'Браузеры ещё не запускались.'
                    print(f'[WARNING] {self.session_label or "Звук"}: {detail} {suffix}', flush=True)
                self.last_error = detail
                for leg in self.legs:
                    leg.audio_error = detail
                return False
            self.audio_ready = True
            self.last_error = ''
            for index, leg in enumerate(self.legs):
                leg.audio_error = ''
                self.mixer.enabled[index] = leg.enabled
            return True

    async def _close(self):
        self.running = False
        self.audio_ready = False
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        await asyncio.to_thread(self.routes.restore)
        await asyncio.to_thread(self.mixer.close)
        self.opened = False
        self.owned_browsers.clear()
        self.pages.clear()
        if self.capacity_pool:
            await self.capacity_pool.release(self)
        self.routed = [False] * len(self.legs)
        self.router.clear()
        for leg in self.legs:
            leg.state = 'отключён'
            leg.finished_at = None
            leg.search_started_at = None
            leg.search_error = ''
            leg.settings_groups = None
            leg.peer_preferences = None
            leg.pending_settings = None
            leg.settings_revision += 1
            leg.settings_editing = False
            leg.auto_failures = 0
            leg.audio_error = ''
            leg.started_at = None
            leg.started_unix = None

    def _audio_tick(self):
        if not self.running or not self.audio_ready:
            return
        call_audio = getattr(self, '_call_audio_active', (True,) * len(self.legs))
        routed = tuple(
            leg.enabled
            and (not (IS_LINUX and (self.site_controls or self.requires_audio_route) and not self.page_audio) or self.routed[index])
            for index, leg in enumerate(self.legs)
        )
        enabled = tuple(ready and active for ready, active in zip(routed, call_audio))
        filters = getattr(self, 'notification_filters', ())
        incoming = [[] for _ in self.legs]
        for _ in range(len(self.mixer.received)):
            try:
                index, pcm = self.mixer.received.popleft()
            except IndexError:
                break
            if enabled[index] or (routed[index] and index < len(filters) and filters[index]):
                incoming[index].append(pcm)
        for index, chunks in enumerate(incoming):
            if chunks:
                pcm = b''.join(chunks)
                if len(pcm) > SAMPLES * 2 * 6:
                    dropped = len(pcm) // 2 - SAMPLES * 3
                    pcm = pcm[-SAMPLES * 2 * 3:]
                    self.router.clear(index)
                    if index < len(filters) and filters[index]:
                        discard = getattr(filters[index], 'discard', None)
                        if discard:
                            discard(dropped)
                        else:
                            filters[index].reset()
                for offset in range(0, len(pcm), 9600):
                    output = self.filter_remote(index, pcm[offset:offset+9600])
                    if enabled[index]:
                        self.router.feed_remote(index, output)
        frames = self.router.tick(enabled)
        for index, frame in enumerate(frames):
            self.mixer.outputs[index].put(frame)

    async def _pump(self):
        attach = getattr(self.mixer, 'set_audio_callback', None)
        if attach and await asyncio.to_thread(attach, self._audio_tick):
            try:
                while self.running:
                    await asyncio.sleep(.1)
            finally:
                await asyncio.to_thread(attach, None)
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        from concurrent.futures import ThreadPoolExecutor
        # Audio cannot wait behind slow PowerShell/process-enumeration jobs on a weak PC.
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='Nekto audio clock')
        try:
            while self.running:
                if not self.audio_ready:
                    deadline = loop.time()
                    await asyncio.sleep(0.1)
                    continue
                worker = loop.run_in_executor(executor, self._audio_tick)
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    await asyncio.gather(worker, return_exceptions=True)
                    raise
                deadline += 0.02
                if deadline < loop.time() - 0.1:
                    deadline = loop.time()
                await asyncio.sleep(max(0, deadline - loop.time()))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def filter_remote(self, index, pcm):
        filters = getattr(self, 'notification_filters', ())
        sound_filter = filters[index] if index < len(filters) else None
        if sound_filter:
            try:
                return sound_filter.process(pcm)
            except Exception as exc:
                filters[index] = None
                log.warning('Браузер %s: фильтр уведомлений отключён (%s); исходный звук сохранён.', index + 1, type(exc).__name__)
        return pcm

    async def _watch(self):
        while self.running:
            stalled = time.monotonic() - self.mixer.last_frame > 2
            previous_error = self.last_error
            if self.audio_ready:
                self.last_error = self.mixer.error or ('Аудиомикшер перестал отвечать.' if stalled else '')
            for index, leg in enumerate(self.legs):
                if self.last_error:
                    leg.audio_error = self.last_error
                elif previous_error and leg.audio_error == previous_error:
                    leg.audio_error = ''
                leg.state = 'ошибка аудио' if leg.audio_error else 'звук подключён' if self.routed[index] else 'ожидание аудиоустройства'
            await asyncio.sleep(0.5)

    async def _route_audio(self):
        from linux_backend import AudioServerUnavailable

        last_route_failure = None
        while self.running:
            if not self.audio_healthy():
                ready = await self._connect_native_audio()
                if IS_LINUX and not ready:
                    for index, routed in enumerate(self.routed):
                        if routed:
                            self.set_audio_route(index, False)
                    await asyncio.sleep(2)
                    continue
            for index, choice in enumerate(self.choices):
                try:
                    if self.site_controls and not self.page_audio and index >= len(self.pages):
                        continue
                    call_audio = getattr(self, '_call_audio_active', ())
                    verify_streams = IS_LINUX and index < len(call_audio) and call_audio[index]
                    route_check = {'require_streams': True} if verify_streams else {}
                    if self.routed[index]:
                        if await asyncio.to_thread(self.routes.is_assigned, index, **route_check):
                            continue
                        self.set_audio_route(index, False)
                    if not await asyncio.to_thread(self.browser_ready, choice):
                        continue
                    async with self.route_lock:
                        if self.routed[index]:
                            continue
                        await asyncio.to_thread(self.routes.assign, [index])
                        if verify_streams and not await asyncio.to_thread(self.routes.is_assigned, index, **route_check):
                            continue
                        self.set_audio_route(index, True)
                        self.legs[index].audio_error = '' if self.audio_ready else self.last_error
                    if self.audio_ready:
                        print(f'[OK] {choice.name}: звук подключён к Discord-мосту.', flush=True)
                except BrowserAudioPending:
                    # No audio before the first call is normal; retry when Windows exposes it.
                    self.set_audio_route(index, False)
                except AudioServerUnavailable as exc:
                    for channel, leg in enumerate(self.legs):
                        if self.routed[channel]:
                            self.set_audio_route(channel, False)
                        leg.audio_error = str(exc)
                    if last_route_failure != str(exc):
                        log.warning('%s: %s', self.session_label or 'Звук', exc)
                    last_route_failure = str(exc)
                    break
                except Exception as exc:
                    if IS_LINUX:
                        self.set_audio_route(index, False)
                    detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    if self.legs[index].audio_error != detail:
                        print(f'[WARNING] {choice.name}: {detail}', flush=True)
                    self.legs[index].audio_error = detail
            else:
                last_route_failure = None
            await asyncio.sleep(1)

    def set_audio_route(self, index, ready):
        self.routed[index] = ready

    async def next_partner(self, index):
        raise RuntimeError('Поиск следующего собеседника выполняется вручную в браузере.')

    async def find_partner(self, index):
        raise RuntimeError('Поиск выполняется вручную в браузере.')

    async def disconnect_partner(self, index):
        raise RuntimeError('Завершите разговор вручную в браузере.')

    async def connect_audio(self, *, preserve_enabled=False):
        await self.start()
        if not await self._connect_native_audio():
            raise RuntimeError(self.last_error)
        for factory in (self._pump, self._watch, self._route_audio):
            existing = next((task for task in self.tasks if task.get_coro().__name__ == factory.__name__), None)
            if existing is None or existing.done():
                if existing:
                    if not existing.cancelled():
                        existing.exception()
                    self.tasks.remove(existing)
                self.tasks.append(asyncio.create_task(factory()))
        for index in range(self.browser_count):
            if not self.legs[index].enabled and not preserve_enabled:
                await self.set_leg_enabled(index, True)
            self.mixer.enabled[index] = self.legs[index].enabled
        failures = []
        async with self.route_lock:
            for index in range(self.browser_count):
                try:
                    if await asyncio.to_thread(self.routes.is_assigned, index):
                        self.routed[index] = True
                        self.legs[index].audio_error = ''
                        continue
                    for attempt in range(3):
                        try:
                            await asyncio.to_thread(self.routes.assign, [index])
                            if not await asyncio.to_thread(self.routes.is_assigned, index):
                                raise RuntimeError('Windows не подтвердила аудиоподключение.')
                            break
                        except RuntimeError:
                            if attempt == 2:
                                raise
                        await asyncio.sleep(.25)
                    self.routed[index] = True
                    self.legs[index].audio_error = ''
                except Exception as exc:
                    self.routed[index] = False
                    detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    self.legs[index].audio_error = detail
                    failures.append(f'Браузер {index + 1}: {detail}')
        if failures:
            raise RuntimeError('\n'.join(failures))

    def audio_healthy(self):
        if self.page_audio:
            return self.running and self.audio_ready and all(self.routed[:self.browser_count])
        return self.audio_ready and getattr(self.mixer, 'registered', True) and not self.mixer.error and time.monotonic() - self.mixer.last_frame < 2

    async def restart_audio(self):
        if self.running:
            self.router.clear()
            self.mixer.received.clear()
            for output in self.mixer.outputs:
                output.clear()
            for sound_filter in getattr(self, 'notification_filters', ()):
                if sound_filter:
                    await asyncio.to_thread(sound_filter.reset)
        await self.connect_audio()

    async def set_leg_enabled(self, index, enabled):
        self.legs[index].enabled = bool(enabled)
        self.mixer.enabled[index] = bool(enabled) and self.audio_ready
        self.router.clear(index)
        self.mixer.outputs[index].clear()
        self.legs[index].state = 'аудиоканал включён' if enabled else 'отключён'

    def set_auto_search(self, index, enabled):
        self.legs[index].auto_search = False
        self.legs[index].next_at = None

    def status(self):
        return '\n'.join(f'Аудиоканал {i + 1}: {leg.state}' for i, leg in enumerate(self.legs))

class ManualAudioBridgeManager(BridgeManager):
    requires_audio_route = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.notification_filters = [NotificationFilter.load(), NotificationFilter.load()]

    def browser_command(self, choice, url):
        profile = ROOT / '.tools' / 'manual-audio-profiles' / Path(choice.path).parent.name
        command = [choice.path, '--user-data-dir=' + str(profile)]
        if self.private:
            command.append('--incognito')
        return [*command, url]

    async def launch_browser(self, index, choice):
        if not IS_LINUX:
            await super().launch_browser(index, choice)
            return
        await self.mixer.prepare()
        process = subprocess.Popen(self.browser_command(choice, URL),
                                   env=self.mixer.environment(index), start_new_session=True)
        self.owned_browsers.append(process)
        self.routes.register(choice, process)

    def browser_window_open(self, choice):
        if IS_LINUX:
            return self.routes.browser_ready(choice)
        return super().browser_window_open(choice)

    async def _close(self):
        browsers = tuple(self.owned_browsers)
        try:
            await super()._close()
        finally:
            for sound_filter in self.notification_filters:
                if sound_filter:
                    sound_filter.reset()
            if IS_LINUX:
                from linux_backend import close_browser
                await asyncio.gather(*(asyncio.to_thread(close_browser, browser) for browser in browsers))
            else:
                for browser in browsers:
                    if browser.poll() is None:
                        browser.terminate()


class FirefoxBridgeManager(SiteControls, BridgeManager):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.site_controls = True

    async def start(self):
        async with self.lifecycle_lock:
            if self.running:
                return
            import aiohttp
            import socket
            try:
                if IS_LINUX and not self.page_audio:
                    await self.mixer.prepare()
                if self.capacity_pool:
                    await self.capacity_pool.acquire(self)
                if not self.page_audio:
                    print(f'- {self.session_label or "Звук"}: подготавливаем виртуальные аудиоканалы перед Firefox...', flush=True)
                    if not await self._connect_native_audio():
                        raise RuntimeError(self.last_error or 'Аудиомикшер не готов. Браузеры ещё не запускались.')
                    print('[OK] Виртуальные аудиоканалы готовы. Запускаем Firefox.', flush=True)
                for index, choice in enumerate(self.choices):
                    await self.launch_sequence.wait()
                    with socket.socket() as listener:
                        listener.bind(('127.0.0.1', 0))
                        port = listener.getsockname()[1]
                    command = await asyncio.to_thread(self.browser_command, choice, 'about:blank')
                    command[1:1] = ['--remote-debugging-port', str(port)]
                    if not self.page_audio:
                        command.insert(1, '--remote-allow-system-access')
                    print(f'- Открываем {choice.name}: голосовой мост Firefox...', flush=True)
                    options = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
                    if IS_LINUX and not self.page_audio:
                        options['env'] = self.mixer.environment(index)
                        options['start_new_session'] = True
                    process = subprocess.Popen(command, **options)
                    self.owned_browsers.append(process)
                    if IS_LINUX and not self.page_audio:
                        self.routes.register(choice, process)
                    session = aiohttp.ClientSession()
                    try:
                        websocket = await connect_firefox(session, process, port, choice.name)
                    except BaseException:
                        await session.close()
                        raise

                    def receive(pcm, leg_index=index):
                        if self.legs[leg_index].enabled:
                            self.router.feed_remote(leg_index, pcm)

                    page = FirefoxPage(session, websocket, receive)
                    page.diagnostic_source = f'{self.session_label or "Firefox"}/browser-{index+1}'
                    page.starting = True
                    self.pages.append(page)
                    await page.command('session.new', {'capabilities': {}})
                    if session_journal is not None:
                        try:
                            await page.command('session.subscribe', {'events': ['network.beforeRequestSent', 'network.responseCompleted', 'network.fetchError']})
                        except Exception as exc:
                            diagnostic_error('diagnostics.network_subscription_failed', exc, source=page.diagnostic_source)
                        diagnostic_event('diagnostics.coverage', source=page.diagnostic_source,
                                         control_websocket_codes=True, site_websocket_codes=False, observer_only=True)
                    page.chrome_context_id = await wait_firefox_context(page, chrome=True)
                    page.context_id = await wait_firefox_context(page, create_missing=True)
                    await page.command('browsingContext.navigate', {'context': page.context_id, 'url': URL, 'wait': 'interactive'})
                    self.launch_sequence.ready()
                    page.starting = False
                    self.legs[index].state = 'Ожидание звонка'
                    print(f'[OK] {choice.name}: Firefox готов, кнопки панели подключены.', flush=True)
                self.running = self.opened = True
                await self._connect_native_audio()
                self.tasks = [asyncio.create_task(self._pump()), asyncio.create_task(self._watch()), asyncio.create_task(self._route_audio())]
            except BaseException:
                await self._close()
                raise

    async def _close(self):
        self.running = False
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        pages = list(self.pages)
        await asyncio.gather(*(asyncio.wait_for(page.command('browser.close'), timeout=3) for page in pages), return_exceptions=True)
        await asyncio.gather(*(page.close() for page in pages), return_exceptions=True)
        async def close_owned(process):
            if IS_LINUX:
                from linux_backend import close_browser
                await asyncio.to_thread(close_browser, process)
                return
            if process.poll() is None:
                try:
                    await asyncio.to_thread(process.wait, timeout=1)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    await asyncio.to_thread(process.wait, timeout=3)
        await asyncio.gather(*(close_owned(process) for process in self.owned_browsers))
        await super()._close()
        for leg in self.legs:
            leg.auto_search = False
            leg.next_at = None
            leg.error = ''


class NativeFirefoxBridgeManager(FirefoxBridgeManager):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._call_audio_lock = threading.Lock()
        self._call_audio_active = [True] * len(self.legs)
        self.page_audio = False
        self.site_controls = True
        self.notification_filters = [NotificationFilter.load() for _ in self.legs]
        from urllib.parse import urlsplit
        parsed = urlsplit(URL)
        self.microphone_origin = f'{parsed.scheme}://{parsed.netloc}'

    _pump = BridgeManager._pump
    connect_audio = BridgeManager.connect_audio

    def _audio_tick(self):
        with self._call_audio_lock:
            super()._audio_tick()

    def set_call_audio(self, index, active):
        with self._call_audio_lock:
            if self._call_audio_active[index] == active:
                return
            self._call_audio_active[index] = active
            self._discard_browser_audio(index, preserve_filter=active)

    def set_audio_route(self, index, ready):
        if not IS_LINUX:
            return super().set_audio_route(index, ready)
        with self._call_audio_lock:
            if self.routed[index] != ready:
                self._discard_browser_audio(index)
                self.routed[index] = ready

    def _discard_browser_audio(self, index, *, preserve_filter=False):
        self.router.clear(index, clear_monitor=True)
        sound_filter = self.notification_filters[index]
        if sound_filter and not preserve_filter:
            sound_filter.reset()
        received = self.mixer.received
        for _ in range(len(received)):
            channel, frame = received.popleft()
            if channel != index:
                received.append((channel, frame))
            elif preserve_filter and sound_filter:
                self.filter_remote(index, frame)
        if preserve_filter and self.notification_filters[index]:
            self.notification_filters[index].suppress_pending_output()
        for output in self.mixer.outputs:
            output.clear()
        discard_playback = getattr(self.mixer, 'discard_call_playback', None)
        if discard_playback:
            discard_playback()
            return
        for pending in getattr(self.mixer, 'playback', ()):
            for _ in range(pending.qsize()):
                try:
                    pending.get_nowait()
                except queue.Empty:
                    break

    async def set_leg_enabled(self, index, enabled):
        await BridgeManager.set_leg_enabled(self, index, enabled)
        sound_filter = self.notification_filters[index]
        if sound_filter:
            await asyncio.to_thread(sound_filter.reset)

    def notify_status(self):
        signature = (self.running, self.audio_ready, self.last_error, tuple(self.routed),
                     tuple((leg.enabled, leg.auto_search, leg.state, leg.started_at, leg.started_unix,
                            leg.next_at, leg.error, leg.audio_error, leg.settings_editing,
                            leg.settings_revision, repr(leg.peer_preferences),
                            captcha_panel_status(leg) if leg.error == CAPTCHA_REQUIRED else None) for leg in self.legs))
        if signature == getattr(self, '_notified_status', None):
            return
        self._notified_status = signature
        owner = getattr(self, 'owner_bot', None)
        for panel in tuple(getattr(owner, 'panels', {}).values()):
            panel.changed.set()
        fleet = getattr(owner, 'fleet', None)
        for panel in tuple(getattr(fleet, 'admin_panels', {}).values()):
            panel.changed.set()

    async def _poll_browser_status(self, index, page, failures):
        attempt_started = time.monotonic()
        try:
            try:
                if getattr(getattr(page, 'websocket', None), 'closed', False):
                    raise RuntimeError('Соединение с Firefox закрыто.')
                active = False if getattr(page, 'read_call_status', None) else bool(await self._button(page, 'end'))
                await self._update_call_state(page, index, active)
                failures[index] = None
                if hasattr(self, '_status_checked'):
                    self._status_checked[index] = time.monotonic()
                if session_journal is not None:
                    session_journal.change('browser.status_poll', f'{self.session_label or "Firefox"}/browser-{index+1}', healthy=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if session_journal is not None:
                    session_journal.change('browser.status_poll', f'{self.session_label or "Firefox"}/browser-{index+1}',
                                           healthy=False, error_type=type(exc).__name__, message=str(exc))
                recovered = False
                if isinstance(page, FirefoxPage) and not page.websocket.closed and time.monotonic() - page.last_context_repair >= 3:
                    page.last_context_repair = time.monotonic()
                    try:
                        await asyncio.wait_for(page.recover_context(URL), timeout=1)
                        await self._update_call_state(page, index, False)
                        failures[index] = None
                        if hasattr(self, '_status_checked'):
                            self._status_checked[index] = time.monotonic()
                        recovered = True
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass
                if recovered:
                    self.notify_status()
                else:
                    if failures[index] is None:
                        failures[index] = attempt_started
                    if getattr(getattr(page, 'websocket', None), 'closed', False):
                        self.legs[index].error = 'Браузер закрыт или связь потеряна'
                    elif time.monotonic() - failures[index] >= 10:
                        self.legs[index].error = 'Вкладка недоступна'
                    return
        finally:
            self.notify_status()

    async def _poll_microphone(self, index, page, microphone_failures):
        microphone_started = time.monotonic()
        try:
            if getattr(getattr(page, 'websocket', None), 'closed', False):
                return
            microphone = await asyncio.wait_for(page.select_microphone(self.routes.channels[index][1], self.microphone_origin), timeout=getattr(page,'microphone_timeout',1.5))
            microphone_failures[index] = None
            if session_journal is not None:
                session_journal.change('browser.microphone_poll', f'{self.session_label or "Firefox"}/browser-{index+1}', healthy=True, selection=microphone)
            if self.legs[index].audio_error == 'Не удалось проверить выбор микрофона Firefox':
                self.legs[index].audio_error = self.last_error
            if microphone == 'selected':
                print(f'[OK] {self.session_label or "Firefox"} — браузер {index + 1}: выбран виртуальный микрофон {self.routes.channels[index][1]}.', flush=True)
                self.legs[index].audio_error = '' if self.audio_ready else self.last_error
            elif microphone in ('missing', 'unsupported'):
                self.legs[index].audio_error = 'Виртуальный микрофон недоступен' if microphone == 'missing' else 'Проверьте запрос разрешений Firefox'
            if microphone not in ('missing', 'unsupported') and self.routed[index]:
                self.legs[index].audio_error = self.last_error
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if session_journal is not None:
                session_journal.change('browser.microphone_poll', f'{self.session_label or "Firefox"}/browser-{index+1}',
                                       healthy=False, error_type=type(exc).__name__, message=str(exc))
            if microphone_failures[index] is None:
                microphone_failures[index] = microphone_started
                logging.getLogger(__name__).debug('Firefox microphone selection retry (%s)', type(exc).__name__)
            if time.monotonic() - microphone_failures[index] >= 10:
                self.legs[index].audio_error = 'Не удалось проверить выбор микрофона Firefox'
        finally:
            self.notify_status()

    async def _watch(self):
        failures = [None] * len(self.pages)
        microphone_failures = [None] * len(self.pages)
        self._status_checked = [-float('inf')] * len(self.pages)
        linux_ipc = IS_LINUX and isinstance(self, PlaywrightIPCBridgeManager)
        
        # Track last proxy health check time
        last_proxy_check = [0] * len(self.pages)
        
        async def poll(index, page):
            reported = -float('inf')
            if linux_ipc:
                slot = getattr(getattr(self, 'owner_bot', None), 'slot', 1)
                await asyncio.sleep(((slot - 1) * .11 + index * .09) % .5)
            while self.running:
                try:
                    await self._poll_browser_status(index, page, failures)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if time.monotonic() - reported >= 30:
                        log.warning('%s — собеседник %s: проверка статуса будет повторена (%s).', self.session_label or 'Firefox', index + 1, type(exc).__name__)
                        reported = time.monotonic()
                await asyncio.sleep(.5 if linux_ipc else .25)
        async def microphone(index, page):
            reported = -float('inf')
            while self.running:
                try:
                    await self._poll_microphone(index, page, microphone_failures)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if time.monotonic() - reported >= 30:
                        log.warning('%s — собеседник %s: проверка микрофона будет повторена (%s).', self.session_label or 'Firefox', index + 1, type(exc).__name__)
                        reported = time.monotonic()
                await asyncio.sleep(.25)
        async def paired():
            reported = -float('inf')
            while self.running:
                if all(time.monotonic() - checked < 1.5 for checked in self._status_checked):
                    try:
                        await self._update_paired_search()
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if time.monotonic() - reported >= 30:
                            log.warning('%s: проверка автопоиска будет повторена (%s).', self.session_label or 'Firefox', type(exc).__name__)
                            reported = time.monotonic()
                await asyncio.sleep(.25)
        
        async def proxy_health_check():
            """Periodically check proxy health and rotate if unhealthy."""
            while self.running:
                if self.proxy_manager:
                    for index in range(self.browser_count):
                        try:
                            proxy = self.proxy_manager.get_proxy_for_browser(index)
                            if proxy:
                                healthy, latency = await self.proxy_manager.check_proxy_health(proxy)
                                if not healthy:
                                    log.warning(f'Proxy {proxy.name} unhealthy for browser {index + 1}, rotating...')
                                    await self.proxy_manager.force_rotate_proxy(index)
                                    # Trigger browser restart with new proxy
                                    if index < len(self.pages) and self.pages[index]:
                                        await self._handle_ban_reconnect(index, 'health_check_failed')
                        except Exception as e:
                            log.warning(f'Proxy health check failed for browser {index + 1}: {e}')
                await asyncio.sleep(30)  # Check every 30 seconds
        
        workers = [asyncio.create_task(poll(index, page)) for index, page in enumerate(self.pages)]
        if not linux_ipc:
            workers.extend(asyncio.create_task(microphone(index, page)) for index, page in enumerate(self.pages))
        if len(self.pages) == 2:
            workers.append(asyncio.create_task(paired()))
        
        # Add proxy health check worker
        workers.append(asyncio.create_task(proxy_health_check()))
        
        try:
            while self.running:
                if self.audio_ready:
                    self.last_error = self.mixer.error or ('Аудиомикшер перестал отвечать.' if time.monotonic() - self.mixer.last_frame > 2 else '')
                await asyncio.sleep(.25)
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def _close(self):
        await super()._close()
        for sound_filter in self.notification_filters:
            if sound_filter:
                sound_filter.reset()


class PlaywrightIPCBridgeManager(NativeFirefoxBridgeManager):
    def __init__(self, *args, proxy_manager=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.worker = None
        self.proxy_manager = proxy_manager
        self.closed_restrictions = set()
        self._restarting_browsers = set()

    async def start(self, *, interactive=True, validate=None):
        async with self.lifecycle_lock:
            if self.running:
                return
            from browser_ipc import BrowserWorker, IPCPage
            try:
                if self.capacity_pool:
                    await self.capacity_pool.acquire(self)
                if IS_LINUX:
                    await self.mixer.prepare()
                if not await self._connect_native_audio():
                    raise RuntimeError(self.last_error or 'Виртуальные аудиоканалы не готовы.')
                
                # Set up auto-restart callback for proxy manager
                if self.proxy_manager:
                    self.proxy_manager.auto_restart_callback = self._on_proxy_restart
                
                # Create a BrowserWorker for each browser with its own proxy
                self.workers = []
                for index in range(self.browser_count):
                    worker = BrowserWorker(session_journal)
                    worker.proxy_manager = self.proxy_manager
                    worker.browser_index = index
                    await worker.start()
                    self.workers.append(worker)
                
                self.worker = self.workers[0]  # Keep reference to first worker for backwards compatibility
                self.running = True
                self.tasks = [asyncio.create_task(self._pump()), asyncio.create_task(self._route_audio())]
                
                # Start proxy health checks if proxy manager is available
                if self.proxy_manager:
                    await self.proxy_manager.start_health_checks()
                
                sequence = self.launch_sequence if interactive else BrowserLaunchSequence()
                for index in range(self.browser_count):
                    if interactive:
                        await sequence.wait()
                    else:
                        await sequence.wait(interactive=False)
                    if validate:
                        await validate()
                    await self._open_worker_browser(index)
                    # Verify proxy is working after launch
                    if self.proxy_manager:
                        proxy = self.proxy_manager.get_proxy_for_browser(index)
                        if proxy:
                            log.info(f'Browser {index + 1} launched with proxy: {proxy.name} ({proxy.url})')
                        else:
                            log.warning(f'Browser {index + 1} launched WITHOUT proxy!')
                    sequence.ready()
                self.running = self.opened = True
                self.tasks.append(asyncio.create_task(self._watch()))
            except BaseException:
                await self._close()
                raise
    
    async def _on_proxy_restart(self, browser_index: int):
        """Called when proxy manager wants to restart a browser with new proxy/identity."""
        if browser_index in self._restarting_browsers:
            log.warning(f'Browser {browser_index + 1} already restarting, skipping duplicate')
            return
        
        self._restarting_browsers.add(browser_index)
        try:
            log.info(f'Auto-restarting browser {browser_index + 1} due to proxy switch/ban')
            
            # Close the current browser
            if hasattr(self, 'workers') and browser_index < len(self.workers):
                worker = self.workers[browser_index]
                if browser_index < len(self.pages) and self.pages[browser_index]:
                    try:
                        await worker.call('close', dict(session=self.pages[browser_index].session), timeout=30)
                        log.info(f'Browser {browser_index + 1} closed successfully')
                    except Exception as e:
                        log.warning(f'Failed to close browser {browser_index + 1}: {e}')
                        # Force close the worker if close failed
                        try:
                            await worker.close()
                        except Exception:
                            pass
            
            # Wait a bit for cleanup
            await asyncio.sleep(1)
            
            # Create new worker for this browser with new proxy/fingerprint
            from browser_ipc import BrowserWorker
            new_worker = BrowserWorker(session_journal)
            new_worker.proxy_manager = self.proxy_manager
            new_worker.browser_index = browser_index
            await new_worker.start()
            
            # Replace the worker in the list
            if hasattr(self, 'workers') and browser_index < len(self.workers):
                old_worker = self.workers[browser_index]
                if old_worker:
                    try:
                        await old_worker.close()
                    except Exception:
                        pass
                self.workers[browser_index] = new_worker
            
            # Reopen browser with new proxy/fingerprint
            await self._open_worker_browser(browser_index)
            
            log.info(f'Browser {browser_index + 1} restarted successfully with new proxy/identity')
            self.legs[browser_index].error = ''
            self.notify_status()
        except Exception as e:
            log.error(f'Failed to restart browser {browser_index + 1}: {e}')
            import traceback
            log.error(traceback.format_exc())
            self.legs[browser_index].error = f'Перезапуск не удался: {e}'
            self.notify_status()
            # Don't discard from restarting set on failure - allow retry
        finally:
            self._restarting_browsers.discard(browser_index)
    
    async def _handle_ban_reconnect(self, browser_index: int, ban_type: str = None):
        """Handle immediate reconnect when a ban is detected - triggers proxy switch and browser restart."""
        if browser_index in self._restarting_browsers:
            log.warning(f'Browser {browser_index + 1} already restarting due to ban, skipping duplicate')
            return
        
        log.info(f'Initiating ban reconnect for browser {browser_index + 1} (ban type: {ban_type})')
        
        # Ensure proxy is rotated immediately
        if self.proxy_manager:
            await self.proxy_manager.force_rotate_proxy(browser_index)
        
        # Delegate to existing proxy restart logic which handles proxy switch + browser restart
        await self._on_proxy_restart(browser_index)
    
    async def _open_worker_browser(self, index):
        choice = self.choices[index]
        profile_name = Path(choice.path).parent.name.replace('installed-chrome-', 'private-chrome-') + '-native'
        profile = ROOT / '.tools' / 'private-profiles' / profile_name
        self.profiles[choice.path] = profile
        source = f'{self.session_label or "Chrome"}/browser-{index+1}'
        environment = self.mixer.environment(index) if IS_LINUX else None
        leg = self.legs[index]
        leg.state = 'Запуск браузера'
        leg.error = ''
        leg.started_at = leg.started_unix = leg.search_started_at = leg.next_at = None
        self.routed[index] = False
        self.notify_status()
        extension_mode = Path(choice.path).parent.name.startswith('sounddlib-chromium-')
        browser_mode = 'Chromium' if extension_mode else 'Chrome'
        extension_dirs = unpacked_extension_dirs(ROOT / 'extension') if extension_mode else ()
        
        # Get proxy and fingerprint from proxy manager BEFORE launching
        proxy = None
        fingerprint_config = None
        if self.proxy_manager:
            if self.proxy_manager.get_proxy_for_browser(index) is None:
                self.proxy_manager._assign_initial_proxies()
            proxy = self.proxy_manager.get_playwright_proxy(index)
            fingerprint = self.proxy_manager.get_fingerprint(index)
            if fingerprint:
                fingerprint_config = fingerprint.to_dict()
            log.info(f'Browser {index + 1} launching with proxy: {proxy.get("server") if proxy else "DIRECT"}, fingerprint: {fingerprint.browser_type.value if fingerprint else "none"}')
        else:
            proxy = await asyncio.to_thread(browser_proxy)
            fingerprint_config = None
            log.warning(f'Browser {index + 1} launching WITHOUT proxy manager')
        
        print(f'- Открываем {choice.name}: {browser_mode} / Playwright / локальный IPC...', flush=True)
        
        # Use the correct worker for this browser index
        worker = self.workers[index] if hasattr(self, 'workers') and index < len(self.workers) else self.worker
        
        metadata = await worker.launch(source, profile=profile, executable=choice.path,
            private=self.private, audio_environment=environment,
            microphone=self.routes.channels[index][1] if not IS_LINUX else None,
            origin=self.microphone_origin, diagnostics=any(flag in sys.argv for flag in ('--network-diagnostics', '--daily-diagnostics')),
            extension_dirs=extension_dirs, proxy=proxy, fingerprint=fingerprint_config)
        for extension in metadata.get('extensions', ()):
            print(f'[OK] {choice.name}: расширение {extension["name"]} {extension["version"]} загружено (ID: {extension["id"]}).', flush=True)
        for warning in metadata.get('extensionWarnings', ()):
            print(f'[WARNING] {choice.name}: {warning}', flush=True)
        if IS_LINUX:
            self.routes.register(choice, SimpleNamespace(pid=metadata.get('browserPid') or metadata['pids'][0],
                poll=lambda owned=worker, session=source: 0 if owned.closed or session in owned.sessions_closed else None))
        page = IPCPage(worker, source)
        if index < len(self.pages):
            self.pages[index] = page
        else:
            self.pages.append(page)
        self.routed[index] = False
        self.set_call_audio(index, False)
        self.router.clear(index)
        leg.started_at = leg.started_unix = leg.search_started_at = leg.next_at = None
        leg.error = leg.search_error = ''
        leg.settings_editing = False
        leg.settings_revision += 1
        try:
            await page.goto(URL)
        except WorkerCommandError as exc:
            if exc.kind == 'ProxyUnavailable':
                leg.state = leg.error = 'Прокси недоступен'
                self.notify_status()
                # Report ban/failure to proxy manager
                if self.proxy_manager:
                    self.proxy_manager.report_ban(index, 'Proxy unavailable')
                raise RuntimeError(f'{choice.name}: прокси недоступен.') from exc
            raise
        leg.state = 'Ожидание звонка'
        print(f'[OK] {choice.name}: сайт открыт браузером, управление подключено через IPC.', flush=True)

    async def recover_browsers(self, *, validate=None):
        from browser_ipc import BrowserWorker
        if not self.running:
            await self.start(interactive=False, validate=validate)
            return []
        failures = []
        async with self.lifecycle_lock:
            # Check each worker individually
            broken = []
            for index in range(self.browser_count):
                worker = self.workers[index] if hasattr(self, 'workers') and index < len(self.workers) else self.worker
                if worker is None or worker.closed or index >= len(self.pages) or self.pages[index].websocket.closed:
                    broken.append(index)
            
            if not broken:
                return []
            
            watchers = [task for task in self.tasks if task.get_coro().__name__ == '_watch']
            for task in watchers:
                task.cancel()
            await asyncio.gather(*watchers, return_exceptions=True)
            self.tasks[:] = [task for task in self.tasks if task not in watchers]
            
            try:
                # Recreate broken workers
                for index in broken:
                    worker = self.workers[index] if hasattr(self, 'workers') and index < len(self.workers) else self.worker
                    if worker is None or worker.closed:
                        if validate:
                            await validate()
                        if worker:
                            await worker.close()
                        # Create new worker with proxy manager
                        new_worker = BrowserWorker(session_journal)
                        new_worker.proxy_manager = self.proxy_manager
                        new_worker.browser_index = index
                        await new_worker.start()
                        if hasattr(self, 'workers'):
                            self.workers[index] = new_worker
                        else:
                            self.worker = new_worker
                
                sequence = BrowserLaunchSequence()
                for index in broken:
                    # Check if banned and switch proxy
                    if self.legs[index].error == 'Бан':
                        self.closed_restrictions.add(index)
                        # Force proxy rotation on ban
                        if self.proxy_manager:
                            await self.proxy_manager.force_rotate_proxy(index)
                    
                    if index in self.closed_restrictions:
                        failures.append(f'Собеседник {index + 1}: ограничение сайта; требуется ручная проверка.')
                        continue
                    
                    try:
                        await sequence.wait(interactive=False)
                        if validate:
                            await validate()
                        
                        worker = self.workers[index] if hasattr(self, 'workers') and index < len(self.workers) else self.worker
                        if index < len(self.pages):
                            await worker.call('close', dict(session=self.pages[index].session), timeout=30)
                        
                        await self._open_worker_browser(index)
                        sequence.ready()
                    except Exception as exc:
                        self.legs[index].error = 'Браузер не восстановлен'
                        failures.append(f'Собеседник {index + 1}: {str(exc) or type(exc).__name__}')
            finally:
                self.tasks.append(asyncio.create_task(self._watch()))
                self.notify_status()
        return failures

    async def connect_audio(self, *, preserve_enabled=False):
        if IS_LINUX:
            await super().connect_audio(preserve_enabled=preserve_enabled)
            self.notify_status()
            return
        await self.start()
        results = await asyncio.gather(*(page.select_microphone(self.routes.channels[index][1],self.microphone_origin,force=True)
                                         for index,page in enumerate(self.pages)),return_exceptions=True)
        failures = []
        try:
            await super().connect_audio(preserve_enabled=preserve_enabled)
        except Exception as exc:
            failures.append(str(exc))
        for index,result in enumerate(results):
            if isinstance(result,BaseException):
                self.legs[index].audio_error = str(result)
                failures.append(f'Браузер {index+1}: {result}')
            elif result in ('missing','unsupported'):
                self.legs[index].audio_error = 'Виртуальный микрофон недоступен'
                failures.append(f'Браузер {index+1}: виртуальный микрофон недоступен')
        self.notify_status()
        if failures:
            raise RuntimeError('\n'.join(failures))

    async def _close(self):
        self.running = False
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        try:
            # Close all workers
            if hasattr(self, 'workers'):
                for worker in self.workers:
                    if worker:
                        await worker.close()
                self.workers.clear()
            if self.worker:
                await self.worker.close()
                self.worker = None
            
            # Stop proxy manager health checks
            if self.proxy_manager:
                await self.proxy_manager.stop_health_checks()
        finally:
            await BridgeManager._close(self)
            for sound_filter in self.notification_filters:
                if sound_filter:
                    sound_filter.reset()


log = logging.getLogger(__name__)

async def _result(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value

class DiscordInputSink(voice_recv.AudioSink):

    def __init__(self, manager: Any) -> None:
        super().__init__()
        self.manager = manager
        self.closed = False
        self.failed = False

    def wants_opus(self) -> bool:
        return False

    def write(self, user: discord.User | discord.Member | None, data: voice_recv.VoiceData) -> None:
        if self.closed or user is None or user.bot or (not data.pcm):
            return
        self.manager.discord_received_frames = getattr(self.manager, 'discord_received_frames', 0) + 1
        packet = getattr(data, 'packet', None)
        if packet is not None and not packet:
            self.manager.discord_concealed_frames = getattr(self.manager, 'discord_concealed_frames', 0) + 1
        self.manager.router.feed_record_discord(user.id, bytes(data.pcm))
        owner = getattr(self.manager, 'owner_bot', None)
        if owner is None or user.id not in owner.authorized_speakers:
            self.manager.discord_rejected_frames = getattr(self.manager, 'discord_rejected_frames', 0) + 1
            return
        try:
            self.manager.feed_discord(user.id, bytes(data.pcm))
        except Exception as exc:
            if not self.failed:
                log.warning('Discord input failed (%s)', type(exc).__name__)
                self.failed = True

    def cleanup(self) -> None:
        self.closed = True

class BridgeBot(commands.Bot):

    def __init__(self, manager: Any, *, slot=1, primary=True) -> None:
        intents = discord.Intents.default()
        intents.voice_states = True
        intents.members = primary
        self.panel_http_guard = PanelHTTPGuard(self)
        # Read owner_ids from environment variable
        owner_ids_env = os.getenv('DISCORD_OWNER_IDS', '').strip()
        owner_ids = set()
        if owner_ids_env:
            for part in owner_ids_env.split(','):
                part = part.strip()
                if part.isdigit():
                    owner_ids.add(int(part))
        super().__init__(command_prefix=(), help_command=None, intents=intents, http_trace=self.panel_http_guard.trace, owner_ids=owner_ids if owner_ids else None)
        self.manager = manager
        self.manager.owner_bot = self
        self.slot = slot
        self.primary = primary
        self.fleet = None
        self.controllers = set()
        self.monitor_enabled = True
        self.operation_lock = asyncio.Lock()
        self.shutdown_lock = asyncio.Lock()
        self.shutdown_complete = False
        self.panels: dict[int, ControlPanel] = {}
        self.bridge_guild_id: int | None = None
        self.deafened = False
        self.synced_guilds = set()
        self.command_sync_lock = asyncio.Lock()
        self.startup_done = False
        self.control_ready = False
        self.stopping = False
        self.ready_task = None
        self.active_controls = set()
        self.authorized_speakers = frozenset()
        self.speaker_task = None
        self.state_path = ROOT / '.tools' / ('panel-state.json' if slot == 1 else f'panel-state-{slot}.json')
        self.saved_panels = {}
        self.last_recording = None
        self.protection_lock = asyncio.Lock()
        self.protection_stop_pending = False
        self.protection_retries = {}
        self.gateway_disconnected = False
        self.voice_reconnecting = False
        self.voice_retry_at = 0
        self.voice_failures = 0
        self.voice_crypto_retry_at = 0
        self.voice_recovery_client = None
        self.voice_recovery_started = None
        try:
            data = json.loads(self.state_path.read_text(encoding='utf-8'))
            self.saved_panels = data.get('panels', {})
            self.deafened = bool(data.get('deafened', False))
            manager.paired_search = manager.browser_count == 2 and bool(data.get('paired_search', False))
            saved_auto = data.get('auto_search', [])
            for i, leg in enumerate(manager.legs):
                leg.auto_search = manager.site_controls and i < len(saved_auto) and bool(saved_auto[i])
                leg.enabled = True
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            pass
        for leg in manager.legs[manager.browser_count:]:
            leg.enabled = False
            leg.auto_search = False
            leg.next_at = None
        self.manager.set_microphone(not self.deafened)

    async def setup_hook(self) -> None:
        install_voice_key_sync()
        install_decoder_drain()
        install_dave_receive()
        local_commands = self.tree.get_commands()
        if await self.tree.fetch_commands():
            self.tree.clear_commands(guild=None)
            try:
                await self.tree.sync()
            finally:
                for command in local_commands:
                    self.tree.add_command(command)

    async def sync_server(self, guild):
        async with self.command_sync_lock:
            if guild.id in self.synced_guilds:
                return
            self.tree.clear_commands(guild=guild)
            if self.primary:
                self.tree.copy_global_to(guild=guild)
            desired = self.tree.get_commands(guild=guild)
            existing = await self.tree.fetch_commands(guild=guild)
            def signature(payload):
                return {key: payload.get(key, default) for key, default in (('name', ''), ('description', ''), ('type', 1), ('options', []), ('default_member_permissions', None), ('nsfw', False))}
            desired_signatures = sorted((signature(command.to_dict(self.tree)) for command in desired), key=lambda item: item['name'])
            actual_signatures = sorted((signature(command.to_dict()) for command in existing), key=lambda item: item['name'])
            if desired_signatures != actual_signatures:
                await self.tree.sync(guild=guild)
            self.synced_guilds.add(guild.id)

    def save_state(self):
        # Unchecked links survive a temporary API failure while another guild saves state.
        for guild_id, panel in self.panels.items():
            if panel.message:
                self.saved_panels[str(guild_id)] = {'channel_id': panel.message.channel.id, 'message_id': panel.message.id}
            else:
                self.saved_panels.pop(str(guild_id), None)
        data = {'panels': self.saved_panels, 'deafened': self.deafened,
                'paired_search': getattr(self.manager, 'paired_search', False),
                'auto_search': [leg.auto_search for leg in self.manager.legs],
                'enabled': [leg.enabled for leg in self.manager.legs]}
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(data), encoding='utf-8')
            temporary.replace(self.state_path)
        except OSError:
            print('[ERROR] Не удалось сохранить панель для перезапуска.', flush=True)

    async def restore_panels(self):
        def is_panel(message):
            if message is None or message.author.id != self.user.id:
                return False
            if message.embeds and message.embeds[0].title in ('Nekto.me', 'Капитошка', 'KapiToshka', MULTI_PANEL_TITLE):
                return True
            return self.manager.browser_count == 5 and any(
                isinstance(item, discord.TextDisplay) and item.content.splitlines()[0:1] == [f'## {MULTI_PANEL_TITLE}']
                for item in message.components)

        for guild in self.guilds:
            previous = self.panels.get(guild.id)
            if previous and previous.message and not previous.is_finished():
                continue
            message = None
            saved = self.saved_panels.get(str(guild.id))
            if saved:
                try:
                    channel = self.get_channel(int(saved['channel_id'])) or await self.fetch_channel(int(saved['channel_id']))
                    if channel.guild.id == guild.id:
                        message = await channel.fetch_message(int(saved['message_id']))
                except (discord.NotFound, discord.Forbidden, KeyError, ValueError, TypeError, AttributeError):
                    pass
            if message is None:
                candidates = []
                channel_ids = set()
                if saved and saved.get('channel_id'):
                    channel_ids.add(int(saved['channel_id']))
                if self.fleet:
                    configured_channel = self.fleet.settings.panel_destination(guild.id, self.slot, self.primary)
                    if configured_channel:
                        channel_ids.add(int(configured_channel))
                for channel in [channel for channel_id in channel_ids if (channel := guild.get_channel(channel_id)) is not None]:
                    permissions = channel.permissions_for(guild.me)
                    if not permissions.view_channel or not permissions.read_message_history:
                        continue
                    try:
                        async for candidate in channel.history(limit=30):
                            if is_panel(candidate):
                                candidates.append(candidate)
                    except (discord.NotFound, discord.Forbidden):
                        continue
                if candidates:
                    message = max(candidates, key=lambda item: item.id)
                    for old in candidates:
                        if old.id != message.id:
                            try:
                                await old.delete()
                            except discord.HTTPException:
                                pass
            if not is_panel(message):
                self.saved_panels.pop(str(guild.id), None)
                continue
            panel = ControlPanel(self, guild.id)
            panel.message = message
            try:
                await panel.refresh()
            except (discord.NotFound, discord.Forbidden):
                panel.stop_updates()
                self.saved_panels.pop(str(guild.id), None)
                continue
            except discord.HTTPException:
                panel.stop_updates()
                raise
            if panel.message is None:
                self.saved_panels.pop(str(guild.id), None)
                continue
            if previous:
                previous.stop_updates()
            self.panels[guild.id] = panel
            self.add_view(panel.message_view, message_id=message.id)
            panel.update_task = asyncio.create_task(panel.update_loop())
        self.save_state()

    async def close(self) -> None:
        async with self.shutdown_lock:
            if self.shutdown_complete:
                return
            await self._close_once()
            self.shutdown_complete = True

    async def _close_once(self) -> None:
        self.stopping = True
        self.control_ready = False
        if self.primary and self.fleet and getattr(self.fleet, 'trials', None):
            await self.fleet.trials.close()
        tasks = [task for task in self.active_controls if task is not asyncio.current_task() and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.active_controls.clear()
        if self.ready_task and self.ready_task is not asyncio.current_task():
            self.ready_task.cancel()
            await asyncio.gather(self.ready_task, return_exceptions=True)
            self.ready_task = None
        if self.speaker_task:
            self.speaker_task.cancel()
            await asyncio.gather(self.speaker_task, return_exceptions=True)
            self.speaker_task = None
        for panel in list(self.panels.values()):
            panel.stop_updates()
        self.panels.clear()
        try:
            async with self.operation_lock:
                try:
                    await self.stop_recording()
                except Exception as exc:
                    log.error('Бот %s: сохранение записи при закрытии (%s).', self.slot, type(exc).__name__)
                for voice in list(self.voice_clients):
                    if voice.is_playing() or voice.is_paused():
                        voice.stop()
                    try:
                        await voice.disconnect(force=True)
                    except Exception as exc:
                        log.warning('Voice disconnect failed (%s)', type(exc).__name__)
                try:
                    await self.manager.stop()
                except Exception as exc:
                    log.warning('Bridge shutdown failed (%s)', type(exc).__name__)
        finally:
            await super().close()

    def check_voice(self, interaction: discord.Interaction, *, connected: bool, public_panel=False) -> str | None:
        self.track_control()
        if self.stopping:
            return 'Бот завершает работу.'
        if not public_panel and not control_allowed(interaction):
            return 'Требуется доступ к управлению ботами.'
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return 'Команда доступна только на сервере Discord.'
        if getattr(self, 'fleet', None) and str(interaction.user.id) in self.fleet.trials.config(interaction.guild.id)['blocks']:
            return 'Ваш доступ к ботам заблокирован. Обратитесь к администрации проекта.'
        if public_panel and getattr(self, 'slot', 0) == 4 and not self.speaker_roles(interaction.guild.id).intersection(
                role.id for role in interaction.user.roles):
            return 'Для управления Nekto.me Multi Bot нужна отдельная роль. Подайте заявку в меню получения доступа.'
        if self.bridge_guild_id is not None and self.bridge_guild_id != interaction.guild.id:
            return 'Мост уже используется на другом сервере.'
        voice_state = interaction.user.voice
        active = next((vc for vc in self.voice_clients if vc.is_connected()), None)
        if active is not None:
            if active.guild.id != interaction.guild.id:
                return 'Бот уже используется на другом сервере.'
            if public_panel and (voice_state is None or voice_state.channel is None or active.channel.id != voice_state.channel.id):
                return 'Вы не в голосовом канале с этим ботом. Подключитесь к его войсу, чтобы пользоваться кнопками.'
        elif connected:
            if self.voice_reconnecting:
                return 'Соединение с голосовым каналом восстанавливается. Попробуйте кнопку после подключения.'
            if public_panel or not control_allowed(interaction):
                return 'Бот не подключён к голосовому каналу. Попросите управляющего подключить его через /подключить.'
        return None

    def track_control(self):
        task = asyncio.current_task()
        if task and task not in self.active_controls:
            self.active_controls.add(task)
            task.add_done_callback(self.active_controls.discard)

    async def join_voice(self, interaction, channel_id, *, validate=None):
        async with self.operation_lock:
            if validate:
                await validate()
            if not discord_gateway_ready(self):
                raise RuntimeError('Соединение с Discord восстанавливается. Дождитесь подключения бота.')
            error = self.check_voice(interaction, connected=False)
            guild = self.get_guild(interaction.guild.id)
            if guild is None:
                raise RuntimeError('Этот бот не добавлен на сервер.')
            current = guild.voice_client
            already_here = current and current.is_connected() and current.channel.id == channel_id
            if error and not (already_here and error == 'Подключитесь к голосовому каналу, в котором находится бот.'):
                raise RuntimeError(error)
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                raise RuntimeError('Выберите обычный голосовой канал.')
            requested = interaction.guild.get_channel(channel_id)
            allowed = requested.permissions_for(interaction.user) if requested else None
            if not allowed or not (allowed.view_channel and allowed.connect):
                raise RuntimeError('У вас нет доступа к этому голосовому каналу.')
            permissions = channel.permissions_for(guild.me)
            if not (permissions.connect and permissions.speak and permissions.view_channel):
                raise RuntimeError('Боту нужны права просматривать канал, подключаться и говорить.')
            if channel.user_limit and len(channel.members) >= channel.user_limit and not permissions.move_members:
                raise RuntimeError('Голосовой канал заполнен.')
            voice = guild.voice_client
            restore_deafened = self.deafened
            created = voice is None or not voice_transport_ready(voice)
            was_running = self.manager.running
            if created and voice is not None and self.voice_recovery_pending(voice):
                raise RuntimeError('Discord уже восстанавливает голосовое соединение. Дождитесь подключения.')
            self.voice_reconnecting = True
            try:
                if created:
                    if voice is not None:
                        await cancel_voice_recovery(voice)
                        await voice.disconnect(force=True)
                    voice = await channel.connect(cls=BridgeVoiceClient, timeout=VOICE_CONNECT_TIMEOUT, reconnect=True, self_deaf=False)
                elif voice.channel.id != channel.id:
                    await voice.move_to(channel)
                if not isinstance(voice, voice_recv.VoiceRecvClient):
                    raise RuntimeError('Клиент Discord не поддерживает приём голоса.')
                await self.manager.start()
                self.bridge_guild_id = guild.id
                self.controllers.add(interaction.user.id)
                if restore_deafened and permissions.deafen_members:
                    await guild.me.edit(deafen=True)
                    self.deafened = True
                else:
                    state = guild.me.voice
                    self.deafened = bool(state and (state.deaf or state.self_deaf))
                self.manager.set_microphone(not self.deafened)
                self.ensure_voice_audio(voice)
                await self.refresh_speakers()
                if self.fleet:
                    self.fleet.settings.bot(guild.id, self.slot)['voice_channel_id'] = channel.id
                    self.fleet.settings.save()
                self.save_state()
                self.voice_retry_at = self.voice_failures = 0
            except BaseException:
                if created and voice:
                    await voice.disconnect(force=True)
                if not was_running:
                    await self.manager.stop()
                raise
            finally:
                self.voice_reconnecting = False

    def play_monitor(self, voice: discord.VoiceClient) -> None:
        if not voice_transport_ready(voice):
            return
        source = voice.source
        if voice.is_playing() or voice.is_paused():
            if isinstance(source, MonitorSource) and source.router is self.manager.router and not source.closed:
                if voice.is_paused():
                    voice.resume()
                return
            if isinstance(voice, voice_recv.VoiceRecvClient):
                voice.stop_playing()
            else:
                voice.stop()

        def finished(error: Exception | None) -> None:
            if error:
                log.warning('Audio monitor ended (%s)', type(error).__name__)
        voice.play(self.manager.audio_source(), after=finished)

    def ensure_voice_audio(self, voice):
        if not voice or not voice_transport_ready(voice):
            return
        connection = getattr(voice, '_connection', None)
        transport = (connection, getattr(connection, 'ws', None), getattr(connection, 'socket', None))
        previous = getattr(voice, '_nekto_audio_transport', None)
        changed = previous is not None and any(old is not new for old, new in zip(previous, transport))
        if isinstance(voice, voice_recv.VoiceRecvClient):
            reader = getattr(voice, '_reader', None)
            if reader and (changed or (getattr(reader, '_nekto_crypto_recover', False) and time.monotonic() - getattr(voice, '_nekto_receive_restart_at', -float('inf')) >= 15)):
                voice._nekto_receive_restart_at = time.monotonic()
                voice.stop_listening()
            sink = voice.sink
            if not voice.is_listening():
                voice.listen(DiscordInputSink(self.manager))
            elif isinstance(sink, DiscordInputSink) and (sink.closed or sink.manager is not self.manager):
                voice.sink = DiscordInputSink(self.manager)
        if changed:
            if isinstance(voice, voice_recv.VoiceRecvClient):
                voice.stop_playing()
            else:
                voice.stop()
        self.play_monitor(voice)
        voice._nekto_audio_transport = transport

    async def start_recording(self):
        router = self.manager.router
        if router.recording and router.recording.active:
            return router.recording.path
        if router.recording:
            try:
                await self.stop_recording()
            except RuntimeError as exc:
                log.warning('Бот %s: предыдущая запись остановлена; создаём новую (%s).', self.slot, exc)
        voice = next((vc for vc in self.voice_clients if vc.is_connected()), None)
        if not voice:
            raise RuntimeError('Сначала подключите выбранного бота к голосовому каналу.')
        if not getattr(self.manager, 'audio_healthy', lambda:False)() or not all(getattr(self.manager, 'routed', [])):
            await self.manager.connect_audio()
        self.ensure_voice_audio(voice)
        preparation = asyncio.create_task(asyncio.to_thread(ConversationRecording, self.slot))
        try:
            recording = await asyncio.shield(preparation)
        except asyncio.CancelledError:
            recording = await preparation
            await asyncio.to_thread(recording.close)
            recording.path.unlink(missing_ok=True)
            raise
        with router.lock:
            router.record_members.clear()
            recording.paused = not router.can_record_call()
            router.recording = recording
        self.last_recording = recording.path
        try:
            for _ in range(100):
                if recording.error:
                    raise RuntimeError(recording.error)
                if recording.samples or recording.paused:
                    return recording.path
                await asyncio.sleep(.02)
            raise RuntimeError('Запись не получает аудиокадры. Восстановите звук выбранного бота.')
        except BaseException:
            with router.lock:
                if router.recording is recording:
                    router.recording = None
                    router.record_members.clear()
            try:
                await asyncio.to_thread(recording.close)
            except Exception as exc:
                log.error('Бот %s: завершение неудачной записи (%s).', self.slot, exc)
            raise

    async def stop_recording(self):
        router = self.manager.router
        with router.lock:
            recording, router.recording = router.recording, None
            router.record_members.clear()
        if recording is None:
            return None
        return await asyncio.to_thread(recording.close)

    def speaker_roles(self, guild_id):
        if self.fleet:
            if self.slot == 4:
                role_id = self.fleet.trials.multi_role_id(guild_id)
                return {role_id} if role_id else set()
            settings = self.fleet.settings.bot(guild_id, self.slot)
            return set(settings.get('role_ids', [CONTROL_ROLE_ID])) | set(settings.get('hidden_role_ids', []))
        return {CONTROL_ROLE_ID}

    async def notify_voice_join(self, member, channel):
        from trial_subscription import has_project_access
        if not self.fleet or member.bot or channel is None:
            return
        voice = next((vc for vc in self.voice_clients
                      if voice_transport_ready(vc) and vc.guild.id == member.guild.id
                      and vc.channel.id == channel.id), None)
        if voice is None:
            return
        guild_id = member.guild.id
        user_id = str(member.id)
        blocked = user_id in self.fleet.trials.config(guild_id).get('blocks', {})
        roles = {role.id for role in member.roles}
        has_access = getattr(self, 'slot', 0) != 4 and has_project_access(guild_id, member.id) or not blocked and (
            bool(self.speaker_roles(guild_id).intersection(roles))
            or member.id in self.authorized_speakers
        )
        if has_access:
            await self.send_voice_guide(member, guild_id)
            return
        guild_settings = self.fleet.settings.guild(guild_id)
        sent_days = guild_settings.get('voice_access_notice_days')
        if not isinstance(sent_days, dict):
            sent_days = {}
            guild_settings['voice_access_notice_days'] = sent_days
        today = datetime.now(timezone.utc).date().isoformat()
        if sent_days.get(user_id) == today:
            return
        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=7)).isoformat()
        sent_days[user_id] = today
        guild_settings['voice_access_notice_days'] = {
            uid: day for uid, day in sent_days.items() if isinstance(day, str) and day >= cutoff
        }
        try:
            self.fleet.settings.save()
        except OSError as exc:
            log.warning('Бот %s: не удалось сохранить суточную отметку ЛС (%s).', self.slot, type(exc).__name__)
        embed = discord.Embed(
            title='🔇 Голос не передаётся',
            description='Вы можете оставаться в голосовом канале и слушать. Сейчас у вас нет роли доступа, поэтому ваш микрофон не передаётся собеседникам Nekto.me через KapiToshka.',
            color=0xE99B35,
        )
        embed.add_field(
            name='Как включить передачу голоса',
            value=f'Откройте [канал получения доступа](https://discord.com/channels/{guild_id}/{ACCESS_GUIDE_CHANNEL_ID}) и выполните инструкцию.',
            inline=False,
        )
        embed.set_footer(text='Это напоминание отправляется не чаще одного раза в день.')
        try:
            await member.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            log.debug('Бот %s: ЛС участника закрыты; уведомление о роли доступа не доставлено.', self.slot)
        except discord.HTTPException as exc:
            log.info('Бот %s: уведомление о роли доступа не доставлено (%s).', self.slot, type(exc).__name__)

    async def send_voice_guide(self, member, guild_id):
        settings = self.fleet.settings.guild(guild_id)
        sent = settings.setdefault('voice_guide_sent', {})
        user_id = str(member.id)
        key = (guild_id, member.id)
        pending = self.fleet.voice_guides_pending
        if user_id in sent or key in pending:
            return
        pending.add(key)
        try:
            panel = self.panels.get(guild_id)
            if panel and panel.message:
                destination = f'Откройте [панель бота {self.slot}]({panel.message.jump_url}) и нажмите **Поиск 1**.'
            else:
                destination = f'Откройте панель бота {self.slot} на сервере и нажмите **Поиск 1**.'
            embed = discord.Embed(
                title='👋 Первый раз с KapiToshka?',
                description=destination + '\nОставайтесь в голосовом канале с этим ботом. Когда статус сменится на **В разговоре**, можно говорить.',
                color=0xE99B35,
            )
            embed.add_field(name='🎛 Что делают кнопки', value=(
                '**Поиск** — найти собеседника.\n'
                '**Skip** — завершить текущий разговор и искать следующего.\n'
                '**Отключить** — завершить разговор или остановить поиск.\n'
                '**Настройки** — выбрать пол и возраст для поиска.\n'
                '**Автопоиск** — искать заново после завершения разговора.\n'
                '**Наушники** — включить или выключить передачу голоса из Discord собеседникам.'
            ), inline=False)
            if self.manager.browser_count == 5:
                embed.set_footer(text='Кнопки 1–5 управляют отдельными собеседниками. Общие действия находятся под ними.')
            elif self.manager.browser_count > 1:
                embed.set_footer(text='1 и 2 — отдельные собеседники. «Всех» и «обоих» действуют сразу на двоих.')
            await member.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            sent[user_id] = True
            self.fleet.settings.save()
        except discord.Forbidden:
            log.debug('Бот %s: ЛС участника закрыты; инструкция не доставлена.', self.slot)
        except (discord.HTTPException, OSError) as exc:
            log.info('Бот %s: отправка или сохранение инструкции (%s).', self.slot, type(exc).__name__)
        finally:
            pending.discard(key)

    def empty_voice_protected(self, guild_id=None):
        if not self.fleet:
            return False
        voice = next((vc for vc in self.voice_clients if vc.is_connected()), None)
        guild_id = guild_id or (voice.guild.id if voice else self.bridge_guild_id)
        if guild_id is None:
            return any(self.fleet.settings.bot(guild.id, self.slot).get('empty_voice_protection', False) for guild in self.guilds)
        enabled = self.fleet.settings.bot(guild_id, self.slot).get('empty_voice_protection', False)
        channel = voice.channel if voice else None
        if channel is None:
            guild = self.get_guild(guild_id)
            channel_id = self.fleet.settings.bot(guild_id, self.slot).get('voice_channel_id')
            channel = guild.get_channel(channel_id) if guild and channel_id else None
        return enabled and (channel is None or not any(not member.bot for member in channel.members))

    async def enforce_empty_voice_protection(self, guild_id=None, *, validate=None):
        if validate:
            await validate()
        # Gateway membership is stale during an outage; never end calls from that cache.
        if discord_gateway_offline(self):
            return
        if not self.empty_voice_protected(guild_id):
            self.protection_stop_pending = False
            self.protection_retries.clear()
            return
        manager = self.manager
        was_active = any(leg.auto_search for leg in manager.legs)
        for index in range(len(manager.legs)):
            manager.set_auto_search(index, False)
        if was_active:
            self.protection_stop_pending = True
            self.save_state()
            for panel in self.panels.values():
                panel.changed.set()
        if self.protection_lock.locked():
            return
        async with self.protection_lock:
            async with self.operation_lock:
                if validate:
                    await validate()
                if discord_gateway_offline(self) or not self.empty_voice_protected(guild_id):
                    self.protection_stop_pending = False
                    return
                if manager.running and manager.site_controls:
                    now = time.monotonic()
                    active = {index for index, leg in enumerate(manager.legs[:manager.browser_count])
                              if (leg.started_at is not None or leg.search_started_at is not None
                                  or leg.state in ('В разговоре', 'Поиск', 'Поиск затянулся'))
                              and leg.state.lower() not in ('бан', 'пройдите капчу')
                              and leg.error not in ('Бан', 'Пройдите капчу')}
                    self.protection_retries = {index: retry for index, retry in self.protection_retries.items() if index in active}
                    indices = [index for index in sorted(active)
                               if now >= self.protection_retries.get(index, (0, 0, -float('inf')))[1]]
                    if indices:
                        diagnostic_event('client.protection_stop', source=f'bot-{self.slot}',
                                         browser_indices=indices, reason='empty-voice-protection')
                    results = await asyncio.gather(*(manager.disconnect_partner(index) for index in indices), return_exceptions=True)
                    for index, result in zip(indices, results):
                        if isinstance(result, Exception):
                            failures, _, reported = self.protection_retries.get(index, (0, 0, -float('inf')))
                            failures += 1
                            now = time.monotonic()
                            if now - reported >= 60:
                                log.warning('Бот %s: защита: завершение собеседника %s будет повторено (%s). Автопоиск выключен.', self.slot, index + 1, type(result).__name__)
                                reported = now
                            self.protection_retries[index] = (failures, now + min(60, 5 * 2 ** min(failures - 1, 4)), reported)
                        else:
                            self.protection_retries.pop(index, None)
                    self.protection_stop_pending = bool(self.protection_retries)
                else:
                    self.protection_stop_pending = False
                    self.protection_retries.clear()

    async def refresh_speakers(self):
        from trial_subscription import has_project_access
        generation = getattr(self, 'speaker_refresh_generation', 0) + 1
        self.speaker_refresh_generation = generation

        def commit(allowed):
            revoked = self.authorized_speakers.difference(allowed)
            self.authorized_speakers = frozenset(allowed)
            with self.manager.router.lock:
                for member_id in list(self.manager.router.members):
                    if member_id not in allowed:
                        self.manager.router.members.pop(member_id, None)
            if revoked:
                for output in getattr(self.manager.mixer, 'outputs', ()):
                    output.clear()

        voice = next((vc for vc in self.voice_clients if voice_transport_ready(vc)), None)
        if discord_gateway_offline(self):
            commit(set())
            return
        if not voice:
            commit(set())
            return
        channel = voice.channel
        members = [member for member in list(channel.members) if not member.bot]
        direct = {member.id for member in members if getattr(self, 'slot', 0) != 4 and has_project_access(voice.guild.id, member.id)}
        if getattr(self, 'fleet', None):
            blocked = self.fleet.trials.config(voice.guild.id)['blocks']
            members = [member for member in members if str(member.id) not in blocked]
        roles = self.speaker_roles(voice.guild.id)
        if self.speaker_refresh_generation != generation or discord_gateway_offline(self):
            return
        active = next((vc for vc in self.voice_clients if voice_transport_ready(vc)), None)
        if active is not voice or voice.channel is not channel:
            commit(set())
            return
        commit(direct | {member.id for member in members if roles.intersection(role.id for role in member.roles)})

    async def watch_speakers(self):
        voice_task = asyncio.create_task(self.watch_voice(), name=f'voice-health-{self.slot}')
        try:
            while not self.is_closed():
                try:
                    await self.enforce_empty_voice_protection()
                    await self.refresh_speakers()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning('Бот %s: проверка ролей (%s)', self.slot, type(exc).__name__)
                    self.authorized_speakers = frozenset()
                    with self.manager.router.lock:
                        self.manager.router.members.clear()
                await asyncio.sleep(5)
        finally:
            voice_task.cancel()
            await asyncio.gather(voice_task, return_exceptions=True)

    async def watch_voice(self):
        reported = -float('inf')
        while not self.is_closed():
            try:
                voice = next((vc for vc in self.voice_clients if voice_transport_ready(vc)), None)
                if voice:
                    recovering = self.voice_reconnecting
                    self.voice_reconnecting = False
                    self.voice_retry_at = self.voice_failures = 0
                    self.voice_recovery_client = self.voice_recovery_started = None
                    if recovering:
                        log.info('Бот %s: голосовое соединение Discord восстановлено.', self.slot)
                        for panel in self.panels.values():
                            panel.changed.set()
                elif (self.control_ready and not self.stopping and discord_gateway_ready(self)
                      and not self.operation_lock.locked() and time.monotonic() >= self.voice_retry_at):
                    async with self.operation_lock:
                        await self.restore_voice()
                    voice = next((vc for vc in self.voice_clients if voice_transport_ready(vc)), None)
                if voice and not self.stopping:
                    if await self.recover_voice_crypto(voice):
                        voice = next((vc for vc in self.voice_clients if voice_transport_ready(vc)), None)
                    self.ensure_voice_audio(voice)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if time.monotonic() - reported >= 30:
                    detail = type(exc).__name__
                    code = getattr(exc, 'code', None)
                    status = getattr(exc, 'status', None)
                    if status is not None:
                        detail += f' HTTP {status}'
                    if code is not None:
                        detail += f' code={code}'
                    message = ' '.join(str(exc).split())[:160]
                    if message:
                        detail += f': {message}'
                    log.warning('Бот %s: восстановление Discord-аудио будет повторено (%s)', self.slot, detail)
                    reported = time.monotonic()
            await asyncio.sleep(1)

    async def recover_voice_crypto(self, voice):
        reader = getattr(voice, '_reader', None)
        failed_since = getattr(voice, '_nekto_crypto_failed_since', None)
        now = time.monotonic()
        if (failed_since is None or now - failed_since < 15
                or not getattr(reader, '_nekto_crypto_recover', False)
                or now < self.voice_crypto_retry_at or self.operation_lock.locked()
                or self.stopping or not self.fleet or not voice_transport_ready(voice)
                or not discord_gateway_ready(self)):
            return False
        async with self.operation_lock:
            # A valid packet or a completed connection replacement cancels recovery.
            if (getattr(voice, '_nekto_crypto_failed_since', None) != failed_since
                    or not getattr(reader, '_nekto_crypto_recover', False)
                    or voice not in self.voice_clients or not voice_transport_ready(voice)):
                return False
            self.voice_crypto_retry_at = now + 60
            log.warning('Бот %s: Discord-аудио не расшифровывается после восстановления приёмника. Обновляем голосовое соединение и ключи.', self.slot)
            await self.restore_voice(force_voice=voice)
            return True

    def voice_recovery_pending(self, voice):
        connection = getattr(voice, '_connection', None)
        if not any(isinstance(task := getattr(connection, name, None), asyncio.Task) and not task.done()
                   for name in ('_runner', '_connector')):
            self.voice_recovery_client = self.voice_recovery_started = None
            return False
        now = time.monotonic()
        if self.voice_recovery_client is not voice:
            self.voice_recovery_client, self.voice_recovery_started = voice, now
        self.voice_reconnecting = True
        timeout = min(120, max(30, float(getattr(connection, 'timeout', 60)) + 10))
        return now - self.voice_recovery_started < timeout

    async def restore_voice(self, *, force_voice=None):
        if not self.fleet or self.stopping:
            return
        if not discord_gateway_ready(self):
            self.voice_reconnecting = True
            return
        if force_voice is None and any(voice_transport_ready(vc) for vc in self.voice_clients):
            self.voice_reconnecting = False
            self.voice_retry_at = self.voice_failures = 0
            self.voice_recovery_client = self.voice_recovery_started = None
            return
        for guild in self.guilds:
            if force_voice is not None and (guild.id != force_voice.guild.id or guild.voice_client is not force_voice):
                continue
            channel_id = (force_voice.channel.id if force_voice is not None
                          else self.fleet.settings.bot(guild.id, self.slot).get('voice_channel_id'))
            channel = guild.get_channel(channel_id) if channel_id else None
            if not isinstance(channel, discord.VoiceChannel):
                continue
            permissions = channel.permissions_for(guild.me)
            if not (permissions.view_channel and permissions.connect and permissions.speak):
                log.warning('Бот %s: нет доступа к сохранённому войсу.', self.slot)
                self.voice_retry_at = time.monotonic() + 60
                continue
            self.voice_reconnecting = True
            stage = 'stale-voice-cleanup'
            started = time.monotonic()
            attempt = self.voice_failures + 1
            try:
                stale = guild.voice_client
                if stale:
                    if force_voice is None and self.voice_recovery_pending(stale):
                        return
                    try:
                        await cancel_voice_recovery(stale)
                        await asyncio.wait_for(stale.disconnect(force=True), timeout=5)
                    finally:
                        stale.cleanup()
                if not discord_gateway_ready(self):
                    return
                stage = 'voice-handshake'
                voice = await channel.connect(cls=BridgeVoiceClient, timeout=VOICE_CONNECT_TIMEOUT, reconnect=True, self_deaf=False)
                self.bridge_guild_id = guild.id
                stage = 'audio-bind'
                if self.deafened and permissions.deafen_members:
                    await guild.me.edit(deafen=True)
                self.manager.set_microphone(not self.deafened)
                self.ensure_voice_audio(voice)
                await self.refresh_speakers()
                self.voice_reconnecting = False
                self.voice_retry_at = self.voice_failures = 0
                self.voice_recovery_client = self.voice_recovery_started = None
                diagnostic_event('discord.voice_restored', source=f'bot-{self.slot}',
                                 guild_id=guild.id, channel_id=channel.id,
                                 elapsed_ms=round((time.monotonic() - started) * 1000),
                                 attempt=attempt)
                for panel in self.panels.values():
                    panel.changed.set()
                print(f'[OK] Бот {self.slot}: подключён к войсу {channel.name}.', flush=True)
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failed = guild.voice_client
                if failed and not voice_transport_ready(failed):
                    try:
                        await cancel_voice_recovery(failed)
                        await asyncio.wait_for(failed.disconnect(force=True), timeout=5)
                    except Exception:
                        pass
                    finally:
                        failed.cleanup()
                self.voice_failures += 1
                base_delay = min(60, 5 * 2 ** min(self.voice_failures - 1, 4))
                delay = round(min(60, base_delay + random.uniform(0, min(5, base_delay * .25))), 1)
                self.voice_retry_at = time.monotonic() + delay
                detail = type(exc).__name__
                code = getattr(exc, 'code', None)
                status = getattr(exc, 'status', None)
                if status is not None:
                    detail += f' HTTP {status}'
                if code is not None:
                    detail += f' code={code}'
                message = ' '.join(str(exc).split())[:160]
                if message:
                    detail += f': {message}'
                handshake = getattr(exc, 'voice_handshake_diagnostics', None)
                if isinstance(handshake, dict):
                    detail += (f'; ожидалось={handshake["waiting_for"]}; Gateway state/server=' +
                               f'{int(handshake["gateway_voice_state_received"])}/'
                               f'{int(handshake["gateway_voice_server_received"])}; '
                               f'UDP={int(handshake["udp_discovery_received"])}; '
                               f'key={int(handshake["voice_key_received"])}')
                diagnostic_error('discord.voice_restore_failed', exc, source=f'bot-{self.slot}',
                                 stage=stage, guild_id=guild.id, channel_id=channel.id,
                                 attempt=self.voice_failures, retry_seconds=delay,
                                 elapsed_ms=round((time.monotonic() - started) * 1000),
                                 **(handshake if isinstance(handshake, dict) else {}))
                log.warning('Бот %s: войс временно недоступен на этапе %s (%s). Повтор через %s сек.; браузеры и аудиомост работают.', self.slot, stage, detail, delay)
                return
        self.voice_reconnecting = False

    async def publish_panel(self, guild_id, channel_id):
        guild = self.get_guild(guild_id)
        if guild is None:
            raise RuntimeError('Этот бот не добавлен на сервер.')
        channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        if not getattr(channel, 'guild', None) or channel.guild.id != guild_id:
            raise RuntimeError('Канал недоступен выбранному боту.')
        permissions = channel.permissions_for(guild.me)
        can_send = permissions.send_messages_in_threads if isinstance(channel, discord.Thread) else permissions.send_messages
        if not (permissions.view_channel and permissions.read_message_history and permissions.embed_links and can_send):
            raise RuntimeError('Выбранному боту нужны права читать историю, отправлять сообщения и встраивать ссылки.')
        async with self.operation_lock:
            view = ControlPanel(self, guild_id)
            embed = await view.embed()
            payload = {'embed': embed} if view.layout is None else {}
            message = await channel.send(**payload, view=view.message_view, allowed_mentions=discord.AllowedMentions.none())
            PanelEditPacer.for_message(message).remember(message, payload.get('embed'), view.message_view)
            previous = self.panels.get(guild_id)
            if previous:
                previous.stop_updates()
                if previous.message:
                    try:
                        await previous.message.delete()
                    except discord.HTTPException:
                        pass
            view.message = message
            self.panels[guild_id] = view
            self.save_state()
            view.update_task = asyncio.create_task(view.update_loop())
            return message


class UnavailableMixer:
    def __init__(self, error='Нет двух независимых рабочих аудиоканалов для этого бота.'):
        self.received = deque(maxlen=32)
        self.outputs = [SampleQueue(), SampleQueue()]
        self.enabled = [False, False]
        self.last_frame = 0
        self.error = error

    async def start(self):
        raise RuntimeError(self.error)

    def close(self):
        self.received.clear()
        for output in self.outputs:
            output.clear()


class MatrixMixer(NativeAudioClock):
    def __init__(self, count):
        self.channels = tuple((f'VBMatrix In {i+1}', f'VBMatrix Out {i+1}', i, i) for i in range(count))
        self.outputs = [SampleQueue() for _ in self.channels]
        self.received = deque(maxlen=32)
        self.receivers = [(self.received, i) for i in range(count)]
        self.enabled = [False] * count
        self.error = ''
        self.last_frame = 0
        self.registered = False
        self.potato = True
        self.edition = 'Matrix Coconut'
        self.process = self.socket = self.thread = None
        self.stopped = threading.Event()
        self.port = 0
        self.sequence = 0
        self.input_sequence = None
        self.replies = deque(maxlen=32)
        self.audio_samples = 0
        self.audio_callbacks = {}
        self.callback_lock = threading.RLock()
        self.audio_ticks = 0
        self.packet_gaps = 0
        self.audio_thread = None
        self.audio_condition = threading.Condition()
        self.pending_ticks = 0

    def configuration(self, incoming_port, outgoing_port):
        import xml.etree.ElementTree as ET
        root = ET.Element('VBAudioMatrixSettings')
        devices = ET.SubElement(root, 'VBAudioMatrixDeviceConfiguration')
        ET.SubElement(devices, 'CLOCKSlot', uniq='CLOCK', master='1', name='Internal Clock')
        ET.SubElement(devices, 'OptionDev', mme='1024', wdm='512', ks='512', asio='0')
        for index in range(len(self.channels)):
            ET.SubElement(devices, 'VAIOSlot', uniq=f'VAIO{index+1}', online='1', color='0',
                          name=f'Browser {index+1}', ODelayOn='0', ODelayMs='0')
        ET.SubElement(devices, 'VBANSlot', uniq='VBAN1', online='1', color='0', name='Python Bridge', ODelayOn='0', ODelayMs='0')
        grid = ET.SubElement(root, 'VBAudioMatrixGridConfiguration')
        for index in range(len(self.channels)):
            for channel in (1, 2):
                ET.SubElement(grid, 'Point', slotin=f'VAIO{index+1}', **{'in':str(channel)},
                              slotout='VBAN1', out=str(index+1), dBGain='-6.02', mute='0', phase='0')
                ET.SubElement(grid, 'Point', slotin='VBAN1', **{'in':str(index+1)},
                              slotout=f'VAIO{index+1}', out=str(channel), dBGain='0', mute='0', phase='0')
        vban = ET.SubElement(root, 'VBANConfiguration')
        ET.SubElement(vban, 'VBAN', status='1', username='KapiToshka', color='00AA9678')
        ET.SubElement(vban, 'VBANStreamIn', index='1', status='1', name='KapiInput', ip='127.0.0.1', port=str(incoming_port), NQ='1')
        ET.SubElement(vban, 'VBANStreamOut', index='1', status='1', name='KapiOutput', ip='127.0.0.1', port=str(outgoing_port),
                      SR='48000', ch=str(len(self.channels)), NQ='0', format='1')
        ET.SubElement(vban, 'VBANCommandIn', index='1', status='1', name='Command1', mouse='0', ip='127.0.0.1', port=str(incoming_port))
        return ET.ElementTree(root)

    def accept_packet(self, packet):
        if len(packet) < 28:
            return None
        magic, rate, samples, channels, encoding, name, sequence = struct.unpack('<4sBBBB16sI', packet[:28])
        if magic != b'VBAN':
            return None
        if rate & 0xe0:
            if name.rstrip(b'\0') == b'Request Reply':
                self.replies.append(packet[28:].decode('utf-8', 'replace'))
            return None
        count = len(self.channels)
        if rate != 3 or encoding != 1 or channels+1 != count or name.rstrip(b'\0') != b'KapiOutput' or len(packet) != 28+(samples+1)*count*2:
            return None
        if self.input_sequence is not None and ((sequence-self.input_sequence)&0xffffffff) >= 0x80000000:
            return None
        if self.input_sequence == sequence:
            return None
        if self.input_sequence is not None:
            self.packet_gaps += max(0, ((sequence-self.input_sequence)&0xffffffff)-1)
        self.input_sequence = sequence
        incoming = np.frombuffer(packet[28:], dtype='<i2').reshape(samples+1, count)
        outgoing = np.zeros_like(incoming)
        for index in range(count):
            if self.enabled[index]:
                receiver, local_index = self.receivers[index]
                receiver.append((local_index, incoming[:,index].tobytes()))
        self.audio_samples += samples+1
        while self.audio_samples >= SAMPLES:
            self.audio_samples -= SAMPLES
            if self.audio_thread is not None:
                with self.audio_condition:
                    self.pending_ticks = min(4, self.pending_ticks+1)
                    self.audio_condition.notify()
            else:
                self.process_audio()
            self.audio_ticks += 1
        for index in range(count):
            if self.enabled[index]:
                outgoing[:,index] = (np.clip(self.outputs[index].take(samples+1), -1, 1)*32767).astype('<i2')
            else:
                self.outputs[index].take(samples+1)
        self.last_frame = time.monotonic()
        header = struct.pack('<4sBBBB16sI', b'VBAN', 3, samples, count-1, 1, b'KapiInput', self.sequence)
        self.sequence = (self.sequence+1)&0xffffffff
        return header+outgoing.tobytes()

    def receive(self):
        while not self.stopped.is_set():
            try:
                packet, address = self.socket.recvfrom(2048)
                if address[0] != '127.0.0.1':
                    continue
                result = self.accept_packet(packet)
                if result is not None:
                    self.socket.sendto(result, ('127.0.0.1', self.port))
            except TimeoutError:
                continue
            except OSError:
                if not self.stopped.is_set():
                    self.error = 'Соединение с аудиомикшером Matrix потеряно.'
                break
            except Exception as exc:
                self.error = f'Ошибка обработки звука Matrix ({type(exc).__name__}).'
                break

    def command(self, text):
        self.socket.sendto(struct.pack('<4sBBBB16sI', b'VBAN', 0x40, 0, 0, 0, b'Command1', 0)+text.encode('utf-8'), ('127.0.0.1', self.port))

    async def start(self):
        import socket
        executable = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)'))/'VB'/'VBAudioMatrix'/'VBAudioMatrixCoconut_x64.exe'
        if not executable.is_file():
            raise RuntimeError('Matrix Coconut не установлен. Запустите setup.bat.')
        result = await asyncio.to_thread(subprocess.run, ['powershell.exe','-NoProfile','-NonInteractive','-Command',
            'Get-Process VBAudioMatrixCoconut,VBAudioMatrixCoconut_x64,VBAudioMatrix,VBAudioMatrix_x64 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id'],
            capture_output=True,text=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.stdout.strip():
            raise RuntimeError('Закройте уже запущенный Matrix: для ботов используется отдельная конфигурация.')
        self.error = '';self.last_frame = 0;self.input_sequence = None;self.sequence = 0;self.replies.clear()
        self.audio_samples = self.audio_ticks = self.packet_gaps = 0
        self.pending_ticks = 0
        self.stopped.clear()
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(('127.0.0.1',0));self.socket.settimeout(.1)
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,1<<20)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as reservation:
            reservation.bind(('127.0.0.1',0));self.port = reservation.getsockname()[1]
        target = ROOT/'.tools'/'audio'/'matrix-settings.xml'
        target.parent.mkdir(parents=True,exist_ok=True)
        self.configuration(self.port,self.socket.getsockname()[1]).write(target,encoding='utf-8',xml_declaration=True)
        startup = subprocess.STARTUPINFO();startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow = 0
        try:
            # Matrix's documented -l parser expects quotes around the filename, not around -l plus filename.
            self.process = subprocess.Popen(f'"{executable}" -l"{target}"',startupinfo=startup, creationflags=getattr(subprocess, 'HIGH_PRIORITY_CLASS', 0x80))
            with self.callback_lock:
                for number in self.audio_callbacks:
                    self.prime_audio(number)
            self.audio_thread = threading.Thread(target=self.audio_worker,name='Nekto Matrix mixer',daemon=True)
            self.audio_thread.start()
            self.thread = threading.Thread(target=self.receive,name='Nekto Matrix audio',daemon=True)
            self.thread.start()
            await self.wait_for_audio()
        except BaseException:
            await asyncio.to_thread(self.close)
            raise

    async def wait_for_audio(self, timeout=90):
        deadline = time.monotonic() + timeout
        reported = time.monotonic()
        while True:
            if self.process.poll() is not None or self.error:
                raise RuntimeError(self.error or 'Matrix завершился при запуске.')
            if self.last_frame:
                self.registered = True
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(f'Matrix не выдал звук за {timeout:g} секунд. Проверьте готовность аудиодрайвера.')
            if time.monotonic() - reported >= 15:
                print('- Matrix ещё запускается, ожидаем аудиокадры...', flush=True)
                reported = time.monotonic()
            await asyncio.sleep(.1)

    def close(self):
        self.registered = False
        self.stopped.set()
        with self.audio_condition:
            self.audio_condition.notify_all()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=1)
        if self.audio_thread and self.audio_thread is not threading.current_thread():
            self.audio_thread.join(timeout=1)
        if self.process:
            if self.process.poll() is None:
                try:
                    self.command('Command.Shutdown;')
                    self.process.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    self.process.terminate();self.process.wait(timeout=3)
            self.process = None
        if self.socket:
            self.socket.close();self.socket = None
        self.thread = None
        self.audio_thread = None
        for output in self.outputs:
            output.clear()
        for receiver, _ in self.receivers:
            receiver.clear()


class MixerChannelFlags:
    def __init__(self, engine, offset):
        self.engine = engine
        self.offset = offset

    def __getitem__(self, index):
        if index not in (0, 1):
            raise IndexError(index)
        return self.engine.enabled[self.offset + index]

    def __setitem__(self, index, value):
        if index not in (0, 1):
            raise IndexError(index)
        self.engine.enabled[self.offset + index] = bool(value)


class MixerPair:
    def __init__(self, hub, number):
        self.hub = hub
        self.number = number
        self.received = deque(maxlen=128)
        self.outputs = hub.engine.outputs[number * 2:number * 2 + 2]
        self.enabled = MixerChannelFlags(hub.engine, number * 2)
        for index in range(2):
            hub.engine.receivers[number * 2 + index] = (self.received, index)
            self.enabled[index] = False

    @property
    def last_frame(self):
        return self.hub.engine.last_frame

    @property
    def registered(self):
        return self.hub.engine.registered

    @property
    def error(self):
        return self.hub.engine.error or next((self.hub.channel_errors[index] for index in
            (self.number * 2, self.number * 2 + 1) if index in self.hub.channel_errors), '')

    async def start(self):
        await self.hub.acquire(self)

    def set_audio_callback(self, callback):
        engine = self.hub.engine
        if not hasattr(engine, 'audio_callbacks'):
            return False
        with engine.callback_lock:
            if callback is None:
                engine.audio_callbacks.pop(self.number, None)
            else:
                if self.number not in engine.audio_callbacks and engine.registered:
                    engine.prime_audio(self.number)
                engine.audio_callbacks[self.number] = callback
        return True

    def close(self):
        self.hub.release(self)


class SharedNativeMixer:
    def __init__(self, count, *, potato=True):
        if not 2 <= count <= 4:
            raise RuntimeError('Системный мост поддерживает до четырёх ботов: восемь независимых аудиоканалов.')
        channels = NATIVE_CHANNELS if potato else BANANA_CHANNELS
        self.engine = SystemMixer(channels[:count * 2], potato=potato)
        self.engine.enabled[:] = [False] * len(self.engine.channels)
        self.channel_errors = {}
        self.verified = False
        self.pairs = [MixerPair(self, number) if number * 2 + 1 < len(self.engine.channels) else
                      UnavailableMixer(f'Banana поддерживает до 5 каналов; для {count} ботов нужны {count * 2}. Требуются дополнительные независимые каналы.')
                      for number in range(count)]
        self.active = set()
        self.lock = threading.RLock()
        self.start_lock = asyncio.Lock()
        self.close_completed = threading.Event()
        self.close_completed.set()
        self.closing = False

    async def acquire(self, pair):
        async with self.start_lock:
            while True:
                with self.lock:
                    closing = self.closing
                    if not closing:
                        healthy = self.engine.registered and not self.engine.error and time.monotonic() - self.engine.last_frame < 2
                        if healthy and pair.error:
                            raise RuntimeError(pair.error)
                        if pair.number in self.active and healthy:
                            return
                        newly_acquired = pair.number not in self.active
                        self.active.add(pair.number)
                if not closing:
                    break
                await asyncio.to_thread(self.close_completed.wait)
            try:
                if self.engine.registered and not healthy:
                    await asyncio.to_thread(self.engine.close)
                if not self.engine.registered:
                    await self.engine.start()
                    if not self.verified:
                        await asyncio.to_thread(self.verify_channels)
                if pair.error:
                    raise RuntimeError(pair.error)
                for number in (pair.number,) if newly_acquired else ():
                    for index in range(2):
                        self.pairs[number].enabled[index] = True
            except BaseException:
                await asyncio.to_thread(self.release, pair)
                raise

    def release(self, pair):
        with self.lock:
            self.active.discard(pair.number)
            for index in range(2):
                pair.enabled[index] = False
                pair.outputs[index].clear()
            pair.received.clear()
            close = not self.active and not self.closing
            if close:
                self.closing = True
                self.close_completed.clear()
        if close:
            try:
                self.engine.close()
                if self.channel_errors:
                    self.verified = False
            finally:
                with self.lock:
                    self.closing = False
                    self.close_completed.set()

    def probe_channel(self, channel):
        initialized = ctypes.windll.ole32.CoInitializeEx(None, 0) if os.name == 'nt' else -1
        try:
            return self._probe_channel(channel)
        finally:
            if initialized >= 0:
                ctypes.windll.ole32.CoUninitialize()

    @staticmethod
    def probe_levels(samples, frequencies):
        samples = np.asarray(samples, dtype=float).reshape(-1)
        size = min(4800, len(samples))
        if size < 960:
            return np.zeros(len(frequencies))
        windows = samples[:len(samples) // size * size].reshape(-1, size)
        phase = np.arange(size) / 48000
        return np.array([float(np.mean(abs(windows @ np.exp(-2j * np.pi * frequency * phase))) * 2 / size)
                         for frequency in frequencies])

    def _probe_channel(self, channel):
        import sounddevice as sd
        render, capture, _, _ = self.engine.channels[channel]
        devices = sd.query_devices()
        wasapi = {i for i, host in enumerate(sd.query_hostapis()) if host['name'] == 'Windows WASAPI'}
        def device(name, incoming):
            candidates = [i for i, row in enumerate(devices) if row['hostapi'] in wasapi
                          and row['name'].startswith(name + ' (')
                          and row['max_input_channels' if incoming else 'max_output_channels'] >= 2]
            if len(candidates) != 1:
                raise RuntimeError(f'Аудиоустройство {name} недоступно.')
            return candidates[0]
        render_id, capture_id = device(render, False), device(capture, True)
        stopped = threading.Event()
        render_tones = (900 + channel * 100, 3100 + channel * 100)
        capture_tones = (2300 + channel * 100, 4100 + channel * 100)
        def provide():
            t = np.arange(960) / 48000
            pcm = (sum(np.sin(2 * np.pi * frequency * t) for frequency in capture_tones) * 1500).astype('<i2').tobytes()
            while not stopped.wait(0.02):
                self.engine.outputs[channel].put(pcm)
        provider = threading.Thread(target=provide, daemon=True)
        try:
            for receiver, _ in self.engine.receivers:
                receiver.clear()
            with sd.InputStream(device=capture_id, samplerate=48000, channels=2, dtype='float32') as incoming:
                provider.start()
                def audio(data, frames, timing, status):
                    t = np.arange(frames) / 48000
                    data[:] = (sum(np.sin(2 * np.pi * frequency * t) for frequency in render_tones) * 0.04)[:, None]
                with sd.OutputStream(device=render_id, samplerate=48000, channels=2, dtype='float32', blocksize=960, callback=audio):
                    samples, overflow = incoming.read(24000)
            own, local_index = self.engine.receivers[channel]
            heard = [np.frombuffer(pcm, dtype='<i2') for index, pcm in list(own) if index == local_index]
            own_levels = self.probe_levels(np.concatenate(heard) if heard else [], render_tones)
            capture_levels = self.probe_levels(np.mean(samples, axis=1) * 32768, capture_tones)
            if np.min(own_levels) < 150 or np.min(capture_levels) < 150:
                edition = getattr(self.engine, 'edition', 'Potato' if self.engine.potato else 'Banana')
                raise RuntimeError(f'{render} / {capture}: устройства видны, но не передают звук. ' + ('Проверьте драйвер Matrix и перезагрузите ПК после установки.' if isinstance(self.engine, MatrixMixer) else f'Проверьте активацию VAIOs Extension {edition}.'))
            for other, (receiver, local) in enumerate(self.engine.receivers):
                if other != channel:
                    chunks = [np.frombuffer(pcm, dtype='<i2') for index, pcm in list(receiver) if index == local]
                    levels = self.probe_levels(np.concatenate(chunks) if chunks else [], render_tones)
                    if np.all(levels > np.maximum(100, own_levels * .1)):
                        self.engine.error = 'Микшер смешивает независимые каналы. Звуковой мост остановлен.'
                        raise RuntimeError(self.engine.error)
        except sd.PortAudioError as exc:
            raise RuntimeError(f'Не удалось открыть {render} / {capture}: {exc}.') from exc
        finally:
            stopped.set()
            if provider.is_alive():
                provider.join(timeout=1)
            self.engine.outputs[channel].clear()
            time.sleep(.1)

    def verify_channels(self):
        import sounddevice as sd
        wasapi = {i for i, host in enumerate(sd.query_hostapis()) if host['name'] == 'Windows WASAPI'}
        vendor = 'VBMatrix' if isinstance(self.engine, MatrixMixer) else 'Voicemeeter'
        devices = [row for row in sd.query_devices() if row['hostapi'] in wasapi and row['name'].startswith(vendor + ' ')]
        print(f'- Устройств {vendor} в Windows: выходов {sum(row["max_output_channels"] > 0 for row in devices)}, микрофонов {sum(row["max_input_channels"] > 0 for row in devices)}. Проверяем звук.', flush=True)
        flags = self.engine.enabled[:]
        callbacks = None
        if hasattr(self.engine, 'audio_callbacks'):
            with self.engine.callback_lock:
                callbacks = self.engine.audio_callbacks.copy()
                self.engine.audio_callbacks.clear()
        for output in self.engine.outputs:
            output.clear()
        self.engine.enabled[:] = [True] * len(flags)
        self.channel_errors.clear()
        try:
            for channel in range(len(self.engine.channels)):
                try:
                    self.probe_channel(channel)
                except RuntimeError as exc:
                    if self.engine.error:
                        raise
                    self.channel_errors[channel] = str(exc)
            available = len(self.engine.channels) - len(self.channel_errors)
            pairs = sum(isinstance(pair, MixerPair) and not pair.error for pair in self.pairs)
            edition = getattr(self.engine, 'edition', 'Potato' if self.engine.potato else 'Banana')
            level = 'OK' if available == len(self.engine.channels) else 'WARNING' if available else 'ERROR'
            print(f'[{level}] {edition}: проверено рабочих каналов {available}, независимых пар {pairs}.', flush=True)
            self.verified = True
        finally:
            for receiver, _ in self.engine.receivers:
                receiver.clear()
            for output in self.engine.outputs:
                output.clear()
            self.engine.enabled[:] = flags
            if callbacks is not None:
                with self.engine.callback_lock:
                    self.engine.audio_callbacks.update(callbacks)
                    for number in callbacks:
                        self.engine.prime_audio(number)


class SharedMatrixMixer(SharedNativeMixer):
    def __init__(self, count):
        if not 1 <= count <= 4:
            raise RuntimeError('Matrix-мост поддерживает от одного до четырёх ботов.')
        self.engine = MatrixMixer(count*2)
        self.channel_errors = {}
        self.verified = False
        self.pairs = [MixerPair(self,number) for number in range(count)]
        self.active = set()
        self.lock = threading.RLock()
        self.start_lock = asyncio.Lock()
        self.close_completed = threading.Event()
        self.close_completed.set()
        self.closing = False


class MixerCapacity:
    def __init__(self):
        self.owner = None
        self.lock = asyncio.Lock()

    async def acquire(self, manager):
        async with self.lock:
            if self.owner is manager:
                return
            previous = self.owner
            if previous:
                owner_bot = getattr(previous, 'owner_bot', None)
                if not previous.running or (owner_bot and any(vc.is_connected() for vc in owner_bot.voice_clients)):
                    label = previous.session_label or 'другим ботом'
                    raise RuntimeError(f'Системный микшер занят: {label}. Для нескольких пар требуются независимые каналы микшера.')
            self.owner = manager
            if previous:
                try:
                    await previous.stop()
                except BaseException:
                    self.owner = None
                    raise

    async def release(self, manager):
        if self.owner is manager:
            self.owner = None


class AdminSettings:
    def __init__(self, *, background=False):
        self.path = ROOT / 'data' / 'admin-settings.json'
        legacy = ROOT / '.tools' / 'admin-settings.json'
        source = self.path if self.path.exists() else legacy
        self.background = background
        self._dirty = False
        self._writer = None
        try:
            self.data = json.loads(source.read_text(encoding='utf-8'))
            if isinstance(self.data, dict):
                self.data = {key: value for key, value in self.data.items() if isinstance(value, dict)}
            else:
                self.data = {}
        except (OSError, ValueError):
            self.data = {}
            if background:
                log.warning('Настройки сервера отсутствуют или повреждены. Настройте каналы и роли заново через /admin; данные доступа автоматически не восстанавливаются.')
        else:
            if source == legacy:
                self._write(self.data)

    def guild(self, guild_id):
        return self.data.setdefault(str(guild_id), {})

    def bot(self, guild_id, slot):
        guild = self.guild(guild_id)
        if not isinstance(guild.get('bots'), dict):
            guild['bots'] = {}
        bots = guild['bots']
        slot = str(slot)
        if not isinstance(bots.get(slot), dict):
            bots[slot] = {}
        return bots[slot]

    def panel_destination(self, guild_id, slot, primary=False):
        settings = self.bot(guild_id, slot)
        if (primary or slot == 1) and not settings.get('panel_channel_configured'):
            return STARTUP_PANEL_CHANNEL_ID
        return settings.get('panel_channel_id')

    def save(self):
        if not self.background:
            self._write(self.data)
            return
        self._dirty = True
        if self._writer is None or self._writer.done():
            self._writer = asyncio.create_task(self._save_pending())

    async def _save_pending(self):
        from copy import deepcopy
        while self._dirty:
            self._dirty = False
            snapshot = deepcopy(self.data)
            try:
                await asyncio.to_thread(self._write, snapshot)
            except OSError as exc:
                self._dirty = True
                logging.getLogger(__name__).warning('Настройки Discord: запись на диск не удалась (%s).', type(exc).__name__)
                return

    async def flush(self):
        if self._writer:
            await asyncio.shield(self._writer)
        if self._dirty:
            self.save()
            await asyncio.shield(self._writer)

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        temporary.replace(self.path)


class ConsoleErrorRelay:
    def __init__(self, fleet):
        self.fleet = fleet
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue(maxsize=200)
        self.original = sys.stdout
        self.original_error = sys.stderr
        self.buffer = ''
        self.lock = threading.Lock()
        self.pending = deque(maxlen=100)
        self.task = asyncio.create_task(self.run())
        self.secrets = sorted({value for value in
            [token for _, token in fleet.entries] + [getattr(fleet, 'controller_token', ''), os.getenv('KAPITOSHKA_BRIDGE_SECRET', '')]
            if value}, key=len, reverse=True)
        sys.stdout = self
        sys.stderr = self

    def __getattr__(self, name):
        return getattr(self.original, name)

    def write(self, value):
        self.original.write(value)
        with self.lock:
            self.buffer += value
            while '\n' in self.buffer:
                line, self.buffer = self.buffer.split('\n', 1)
                if re.search(r'\[(?:ERROR|WARNING)\]', line):
                    if ('We are being rate limited.' in line or 'Global rate limit has been hit.' in line
                            or 'Discord ограничил обновления; последнее состояние будет отправлено после паузы.' in line):
                        continue
                    line = re.sub(r'\x1b\[[0-9;]*m', '', line)
                    for secret in self.secrets:
                        line = line.replace(secret, '[TOKEN]')
                    def put(text=line, occurred=int(time.time())):
                        if not self.queue.full():
                            self.queue.put_nowait((text[:1700], occurred))
                    if not self.loop.is_closed():
                        self.loop.call_soon_threadsafe(put)
        return len(value)

    def flush(self):
        self.original.flush()

    async def run(self):
        while True:
            try:
                line, occurred = await asyncio.wait_for(self.queue.get(), timeout=2)
                guild_ids = [guild_id for guild_id, data in self.fleet.settings.data.items() if isinstance(data, dict) and data.get('error_channel_id')]
                self.pending.append([line, set(guild_ids) if guild_ids else None, occurred])
            except asyncio.TimeoutError:
                pass
            main = getattr(self.fleet, 'controller', None) or self.fleet.entries[0][0]
            if not main.is_ready() or getattr(main, 'gateway_disconnected', False):
                continue
            unavailable = set()
            for record in list(self.pending):
                text, remaining, occurred = record
                if remaining is None:
                    remaining = {key for key, data in self.fleet.settings.data.items() if isinstance(data, dict) and data.get('error_channel_id')}
                    if not remaining:
                        continue
                    record[1] = remaining
                for guild_id in list(remaining):
                    if guild_id in unavailable:
                        continue
                    channel_id = self.fleet.settings.guild(guild_id).get('error_channel_id')
                    if not channel_id:
                        remaining.discard(guild_id)
                        continue
                    try:
                        channel = main.get_channel(channel_id) or await main.fetch_channel(channel_id)
                        if not channel.guild or channel.guild.id != int(guild_id):
                            remaining.discard(guild_id)
                            continue
                        content, mentions = self.message(text, occurred)
                        await channel.send(content=content, allowed_mentions=mentions)
                    except (discord.NotFound, discord.Forbidden):
                        remaining.discard(guild_id)
                        continue
                    except (discord.HTTPException, aiohttp.ClientError, OSError, asyncio.TimeoutError, AttributeError, TypeError):
                        unavailable.add(guild_id)
                        continue
                    remaining.discard(guild_id)
                if not remaining:
                    self.pending.remove(record)
            await asyncio.sleep(1)

    @staticmethod
    def message(text, occurred):
        error = '[ERROR]' in text
        heading = '@everyone\n❌ **Ошибка**' if error else '⚠️ **Предупреждение**'
        return (f'{heading} · <t:{occurred}:F>\n```\n{text.replace(chr(96), chr(39))}\n```',
                discord.AllowedMentions(everyone=error, users=False, roles=False, replied_user=False))

    async def close(self):
        sys.stdout = self.original
        sys.stderr = self.original_error
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


class BotFleet:
    def __init__(self, entries):
        self.entries = entries
        self.failures = set()
        self.tasks = []
        self.mixer_capacity = MixerCapacity()
        self.settings = AdminSettings(background=True)
        self.voice_guides_pending = set()
        self.controller_token = os.getenv('DISCORD_CONTROLLER_TOKEN', '').strip()
        self.controller = None
        if self.controller_token:
            if any(token == self.controller_token for _, token in entries):
                raise RuntimeError('DISCORD_CONTROLLER_TOKEN должен отличаться от токенов голосовых ботов.')
            from access_applications import create_controller
            self.controller = create_controller(self)
            for voice_bot, _ in entries:
                voice_bot.primary = False
                voice_bot.tree.clear_commands(guild=None)
        from access_applications import AccessService
        self.trials = AccessService(self, require_control)
        self.admin_panels = {}
        self.error_relay = None
        self.startup_announced = False
        sequence = BrowserLaunchSequence()
        for bot, _ in entries:
            bot.manager.launch_sequence = sequence
        self.configure_native_audio()

    def announce_ready(self):
        if self.startup_announced or any(not bot.control_ready for bot, _ in self.entries):
            return
        self.startup_announced = True
        connected = sum(any(vc.is_connected() for vc in bot.voice_clients) for bot, _ in self.entries)
        print(f'[OK] Запуск завершён. Готово ботов: {len(self.entries)}. В войсе: {connected}. Админ-панель: /admin.', flush=True)

    def configure_native_audio(self):
        entries = self.entries
        native = [bot for bot, _ in entries if not bot.manager.page_audio]
        if IS_LINUX:
            from linux_backend import LinuxAudioInventory, LinuxMixer
            self.native_mixer = None
            if not hasattr(self, '_linux_audio_inventory'):
                self._linux_audio_inventory = LinuxAudioInventory()
            for bot in native:
                previous = bot.manager.mixer
                if not isinstance(previous, LinuxMixer) or getattr(bot.manager, '_linux_slot', None) != bot.slot:
                    bot.manager.mixer = LinuxMixer(ROOT, bot.slot, SampleQueue, count=bot.manager.browser_count)
                    bot.manager._linux_slot = bot.slot
                bot.manager.routes.mixer = bot.manager.mixer
                bot.manager.routes.channels = bot.manager.mixer.channels
                bot.manager.routes.shared_inventory = self._linux_audio_inventory
                bot.manager.mixer.route_inventory = self._linux_audio_inventory
            for bot, _ in entries:
                bot.fleet = self
                bot.manager.owner_bot = bot
                bot.manager.session_label = f'Бот {bot.slot}'
                bot.manager.capacity_pool = None
            return
        potato = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'VB' / 'Voicemeeter' / 'voicemeeter8_x64.exe'
        matrix = potato.parent.parent / 'VBAudioMatrix' / 'VBAudioMatrixCoconut_x64.exe'
        self.native_mixer = (SharedMatrixMixer(len(native)) if native and matrix.is_file() else
                             SharedNativeMixer(len(native), potato=potato.is_file()) if len(native) > 1 else None)
        for number, bot in enumerate(native):
            if self.native_mixer:
                bot.manager.mixer = self.native_mixer.pairs[number]
                if isinstance(bot.manager.mixer, MixerPair):
                    bot.manager.routes.channels = self.native_mixer.engine.channels[number * 2:number * 2 + 2]
                else:
                    used = {row[0] for row in self.native_mixer.engine.channels[:(len(self.native_mixer.engine.channels) // 2) * 2]}
                    unused = [row for row in NATIVE_CHANNELS if row[0] not in used]
                    offset = (number - len(self.native_mixer.engine.channels) // 2) * 2
                    bot.manager.routes.channels = unused[offset:offset + 2]
            bot.manager.routes.state = ROOT / '.tools' / 'audio' / ('restore-routes.json' if bot.primary else f'restore-routes-{bot.slot}.json')
        for bot, _ in entries:
            bot.fleet = self
            bot.manager.owner_bot = bot
            bot.manager.session_label = f'Бот {bot.slot}'
            bot.manager.capacity_pool = None
            if not bot.manager.page_audio and not self.native_mixer:
                bot.manager.capacity_pool = self.mixer_capacity

    def available(self, guild_id):
        return [bot for bot, _ in self.entries if (bot.primary or bot.control_ready) and bot.is_ready() and not bot.is_closed() and bot.get_guild(guild_id)]

    def admin_publication_lock(self, guild_id):
        if not hasattr(self, 'admin_publication_locks'):
            self.admin_publication_locks = {}
        return self.admin_publication_locks.setdefault(guild_id, asyncio.Lock())

    async def publish_admin(self, interaction):
        await interaction.response.defer(ephemeral=True)
        async with BotFleet.admin_publication_lock(self, interaction.guild.id):
            await BotFleet._publish_admin(self, interaction)

    async def _publish_admin(self, interaction):
        guild_id = interaction.guild.id
        from admin_tools import UnifiedAdminPanel
        view = UnifiedAdminPanel(self, guild_id)
        main = getattr(self, 'controller', None) or self.entries[0][0]
        channel = main.get_channel(interaction.channel_id) or await main.fetch_channel(interaction.channel_id)
        embed = await view.embed()
        view.message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        PanelEditPacer.for_message(view.message).remember(view.message, embed, view)
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        if main.stopping:
            view.stop()
            return
        previous = self.admin_panels.get(guild_id)
        if previous:
            previous.stop_updates()
            try:
                if previous.message:
                    await previous.message.delete()
            except discord.HTTPException:
                pass
        self.admin_panels[guild_id] = view
        self.settings.guild(guild_id)['admin_panel'] = {'channel_id': view.message.channel.id, 'message_id': view.message.id}
        self.settings.save()
        view.start_updates()

    async def restore_admin(self):
        main = getattr(self, 'controller', None) or self.entries[0][0]
        for guild in main.guilds:
            async with BotFleet.admin_publication_lock(self, guild.id):
                if guild.id not in self.admin_panels:
                    await BotFleet._restore_admin(self, main, guild)
                elif self.admin_panels[guild.id].message:
                    self.admin_panels[guild.id].start_updates()

    async def _restore_admin(self, main, guild):
        saved = self.settings.guild(guild.id).get('admin_panel')
        if not saved:
            return
        try:
            channel = main.get_channel(saved['channel_id']) or await main.fetch_channel(saved['channel_id'])
            if channel.guild.id != guild.id:
                return
            message = await channel.fetch_message(saved['message_id'])
            if message.author.id != main.user.id:
                return
            from admin_tools import UnifiedAdminPanel
            view = UnifiedAdminPanel(self, guild.id)
            view.message = message
            for row in getattr(message, 'components', ()):
                for item in getattr(row, 'children', ()):
                    if getattr(item, 'custom_id', None) == 'nekto:admin:bot':
                        selected = next((option.value for option in item.options if option.default), None)
                        if selected in {str(bot.slot) for bot, _ in self.entries}:
                            view.selected_slot = int(selected)
            view.update_options()
            self.admin_panels[guild.id] = view
            main.add_view(view, message_id=message.id)
            view.start_updates()
        except discord.NotFound as exc:
            if exc.code == 10008:
                self.settings.guild(guild.id).pop('admin_panel', None)
                self.settings.save()
            return
        except discord.Forbidden:
            log.warning('Admin: основной бот не может открыть сохранённую панель сервера %s; проверьте доступ к каналу.', guild.id)
            return

    async def reconnect(self, bots, restart=False):
        failures = []
        for bot in bots:
            async with bot.operation_lock:
                if getattr(bot, 'stopping', False) or getattr(bot, 'is_closed', lambda: False)():
                    failures.append(f'Бот {bot.slot}: бот выключен или завершает работу.')
                    continue
                voice = next((vc for vc in bot.voice_clients if vc.is_connected()), None)
                previous_modes = [(leg.auto_search, leg.enabled) for leg in bot.manager.legs] if restart else None
                try:
                    if restart:
                        if not bot.manager.page_audio and hasattr(bot.manager, 'restart_audio'):
                            await bot.manager.restart_audio()
                        else:
                            await bot.manager.stop()
                            await bot.manager.connect_audio()
                    else:
                        await bot.manager.connect_audio()
                    if previous_modes is not None:
                        bot.manager._paired_seen_active = [False] * len(bot.manager.legs)
                        bot.manager._paired_restarting = False
                        bot.manager._paired_next_at = None
                        bot.manager._paired_start_pending = set()
                        for index, (auto_search, enabled) in enumerate(previous_modes[:bot.manager.browser_count]):
                            await bot.manager.set_leg_enabled(index, enabled)
                            bot.manager.set_auto_search(index, auto_search)
                        bot.save_state()
                    await bot.refresh_speakers()
                except Exception as exc:
                    detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    failures.append(f'Бот {bot.slot}: {detail}')
                    log.error('Бот %s: переподключение: %s', bot.slot, detail)
                finally:
                    if voice and voice.is_connected():
                        try:
                            bot.ensure_voice_audio(voice)
                        except Exception as exc:
                            detail = f'Бот {bot.slot}: не удалось восстановить Discord-аудио ({type(exc).__name__}).'
                            failures.append(detail)
                            log.error(detail)
        return failures

    async def recheck(self, bots, *, validate=None):
        async def check(bot):
            failures = []
            async with bot.operation_lock:
                if validate:
                    await validate()
                if getattr(bot, 'stopping', False) or getattr(bot, 'is_closed', lambda: False)():
                    return [f'Бот {bot.slot}: бот выключен или завершает работу.']
                manager = bot.manager
                modes = [(leg.auto_search, leg.enabled) for leg in manager.legs]
                recover = getattr(manager, 'recover_browsers', None)
                if recover:
                    failures.extend(await recover(validate=validate))
                if not manager.running or len(manager.pages) != manager.browser_count:
                    return failures + [f'Бот {bot.slot}: браузеры не запущены; восстановление не подтверждено.']
                blocked = set()
                def check_attention(index, attention):
                    if attention in ('Бан', 'Пройдите капчу'):
                        blocked.add(index)
                        manager.legs[index].error = attention
                    if attention == 'Пройдите капчу':
                        manager.legs[index].waiting_after_captcha = True
                    if attention:
                        raise RuntimeError(attention)
                def restore_modes():
                    blocked.update(index for index, leg in enumerate(manager.legs) if leg.error in ('Бан', 'Пройдите капчу'))
                    for index, (auto, enabled) in enumerate(modes):
                        manager.legs[index].auto_search = auto and index not in blocked and not (blocked and getattr(manager, 'paired_search', False))
                        manager.legs[index].enabled = enabled
                        manager.mixer.enabled[index] = enabled and manager.audio_ready
                for index, page in enumerate(manager.pages):
                    try:
                        async with manager.action_locks[index]:
                            if isinstance(page, FirefoxPage):
                                await asyncio.wait_for(page.recover_context(URL), timeout=3)
                                await page.evaluate('() => document.readyState')
                            check_attention(index, await manager._attention(page))
                            recover_connection = getattr(page, 'recover_connection', None)
                            if recover_connection:
                                status = await page.read_call_status()
                                check_attention(index, status.get('attention'))
                                transport = status.get('transport') or {}
                                if (not manager.legs[index].waiting_after_captcha and transport.get('reconnect_due') and not status.get('connected')
                                        and not status.get('searching') and not status.get('end')):
                                    if validate:
                                        await validate()
                                    await recover_connection(transport['outage_id'])
                            leg = manager.legs[index]
                            leg.auto_failures = 0
                            if leg.search_error and not await manager._searching(page) and await manager._button(page, 'start'):
                                leg.search_error = ''
                                leg.search_started_at = None
                            await manager._update_call_state(page, index, bool(await manager._button(page, 'end')))
                    except Exception as exc:
                        failures.append(f'Бот {bot.slot}, собеседник {index + 1}: {str(exc) or type(exc).__name__}')
                try:
                    if isinstance(manager, NativeFirefoxBridgeManager):
                        await manager.connect_audio(preserve_enabled=True)
                    else:
                        await manager.connect_audio()
                    restore_modes()
                    if not manager.audio_healthy() or not all(manager.routed[:manager.browser_count]):
                        raise RuntimeError('Не подтверждена готовность всех аудиоканалов.')
                    if isinstance(manager, NativeFirefoxBridgeManager):
                        for index, page in enumerate(manager.pages):
                            try:
                                microphone = await page.select_microphone(manager.routes.channels[index][1], manager.microphone_origin)
                                if microphone in ('missing', 'unsupported'):
                                    raise RuntimeError('Проверьте разрешение виртуального микрофона Firefox.')
                            except Exception as exc:
                                failures.append(f'Бот {bot.slot}, собеседник {index + 1}: микрофон: {str(exc) or type(exc).__name__}')
                except Exception as exc:
                    failures.append(f'Бот {bot.slot}: проверка звука: {str(exc) or type(exc).__name__}')
                finally:
                    # Checking an inactive channel must not enable it or start auto search.
                    restore_modes()
                    if blocked and hasattr(bot, 'save_state'):
                        bot.save_state()
                try:
                    voice = next((vc for vc in bot.voice_clients if vc.is_connected()), None)
                    if voice is None:
                        await bot.restore_voice()
                        voice = next((vc for vc in bot.voice_clients if vc.is_connected()), None)
                    if voice:
                        await bot.refresh_speakers()
                        bot.ensure_voice_audio(voice)
                    else:
                        failures.append(f'Бот {bot.slot}: войс не подключён. Выберите канал в админ-панели.')
                except Exception as exc:
                    failures.append(f'Бот {bot.slot}: Discord: {str(exc) or type(exc).__name__}')
                manager._paired_failures = 0
                for panel in bot.panels.values():
                    panel.changed.set()
            return failures
        outcomes = await asyncio.gather(*(check(bot) for bot in bots), return_exceptions=True)
        failures = []
        for bot, outcome in zip(bots, outcomes):
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError):
                    raise outcome
                detail = f'Бот {bot.slot}: проверка: {str(outcome) or type(outcome).__name__}'
                log.error(detail)
                failures.append(detail)
            else:
                failures.extend(outcome)
        return failures

    async def start_bridges(self):
        for bot, _ in self.entries:
            diagnostic_event('startup.browser_pair_start', source=f'bot-{bot.slot}', browsers=bot.manager.browser_count)
            print(f'- Бот {bot.slot}: запускаем браузеры по одному...', flush=True)
            try:
                await bot.manager.start()
                diagnostic_event('startup.browser_pair_ready', source=f'bot-{bot.slot}', browsers=bot.manager.browser_count)
            except Exception as exc:
                raise RuntimeError(f'Бот {bot.slot}: {exc}') from exc
        total = sum(bot.manager.browser_count for bot, _ in self.entries)
        print(f'[OK] Запущено браузеров: {total}. Голосовых ботов: {len(self.entries)}.', flush=True)

    async def run(self):
        async def serve(bot, token):
            try:
                async with bot:
                    await bot.start(token)
                    stopped = bot.stopping
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.failures.add(bot.slot)
                print(f'[ERROR] Бот {bot.slot}: подключение не удалось ({type(exc).__name__}). Проверьте его токен и добавление на сервер.', flush=True)
            else:
                if not stopped:
                    self.failures.add(bot.slot)
                    print(f'[ERROR] Бот {bot.slot}: Discord-клиент завершился неожиданно. Остальные боты продолжают работу.', flush=True)
        self.tasks = [asyncio.create_task(serve(bot, token)) for bot, token in self.entries]
        if self.controller:
            self.tasks.insert(0, asyncio.create_task(serve(self.controller, self.controller_token)))
        try:
            await asyncio.gather(*self.tasks)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)


def configured_bot_tokens(environment):
    result = [(1, environment.get('DISCORD_TOKEN', '').strip())]
    seen = {result[0][1]}
    for key in sorted(environment, key=lambda key: int(key.rsplit('_', 1)[1]) if re.fullmatch(r'DISCORD_TOKEN_\d+', key) else 0):
        if not re.fullmatch(r'DISCORD_TOKEN_\d+', key):
            continue
        slot = int(key.rsplit('_', 1)[1])
        token = environment[key].strip()
        if slot < 2 or not token:
            continue
        if token in seen:
            raise RuntimeError(f'Токен бота {slot} повторяется. У каждого бота должен быть свой токен.')
        seen.add(token)
        result.append((slot, token))
    return result


class PrivateControl(discord.ui.View):
    def __init__(self, interaction):
        super().__init__(timeout=180)
        self.owner = interaction.user.id
        self.guild_id = interaction.guild.id
        self.public_menu = False

    async def interaction_check(self, interaction):
        if not self.public_menu and not await require_control(interaction):
            return False
        if not interaction.guild or interaction.guild.id != self.guild_id or interaction.user.id != self.owner:
            await interaction.response.send_message('Это меню принадлежит другому пользователю.', ephemeral=True)
            return False
        return True


class VoicePicker(PrivateControl):
    def __init__(self, bot, interaction):
        super().__init__(interaction)
        self.bot = bot

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder='Выберите голосовой канал', channel_types=[discord.ChannelType.voice], min_values=1, max_values=1)
    async def choose(self, interaction, select):
        await interaction.response.defer()
        try:
            await self.bot.join_voice(interaction, select.values[0].id)
            await interaction.edit_original_response(content=f'Бот {self.bot.slot} подключён к <#{select.values[0].id}>.', view=None)
            self.stop()
        except Exception as exc:
            message = str(exc) if isinstance(exc, RuntimeError) else 'Не удалось подключиться. Проверьте права выбранного бота.'
            await interaction.followup.send(message, ephemeral=True)


async def offer_voice_join(interaction, bot):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message('Команда доступна только на сервере.', ephemeral=True)
        return
    voice_state = interaction.user.voice
    if not voice_state or not isinstance(voice_state.channel, discord.VoiceChannel):
        await interaction.response.send_message(f'Куда подключить бота {bot.slot}?', view=VoicePicker(bot, interaction), ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        await bot.join_voice(interaction, voice_state.channel.id)
        await interaction.followup.send(f'Бот {bot.slot} подключён к <#{voice_state.channel.id}>.', ephemeral=True)
    except Exception as exc:
        message = str(exc) if isinstance(exc, RuntimeError) else 'Не удалось подключиться. Проверьте права выбранного бота.'
        await interaction.followup.send(message, ephemeral=True)


class BotSelector(PrivateControl):
    def __init__(self, fleet, interaction, *, join_only=False):
        super().__init__(interaction)
        self.public_menu = not join_only
        self.fleet = fleet
        self.channel_id = interaction.channel_id
        self.candidates = fleet.available(self.guild_id)
        self.selected = self.candidates[0] if self.candidates else None
        self.page = 0
        self.fill_options()
        self.remove_item(self.send_panel if join_only else self.join_selected)

    def fill_options(self):
        options = []
        for bot in self.candidates[self.page * 25:(self.page + 1) * 25]:
            name = f'Бот {bot.slot} — {bot.user.display_name}'
            options.append(discord.SelectOption(label=name[:100], value=str(bot.slot), default=bot is self.selected))
        self.choose.options = options or [discord.SelectOption(label='Нет доступных ботов на сервере', value='none')]
        self.choose.disabled = not self.candidates
        self.join_selected.disabled = self.send_panel.disabled = not self.candidates
        self.back.disabled = self.page == 0
        self.forward.disabled = (self.page + 1) * 25 >= len(self.candidates)
        if len(self.candidates) <= 25:
            self.remove_item(self.back)
            self.remove_item(self.forward)

    def selected_bot(self):
        if not self.selected or not (self.selected.primary or self.selected.control_ready) or not self.selected.is_ready() or self.selected.is_closed() or not self.selected.get_guild(self.guild_id):
            raise RuntimeError('Этот бот сейчас недоступен. Откройте /управление заново.')
        return self.selected

    @discord.ui.select(placeholder='Выберите бота', row=0)
    async def choose(self, interaction, select):
        self.selected = next(bot for bot in self.candidates if str(bot.slot) == select.values[0])
        self.fill_options()
        await interaction.response.edit_message(content=f'Выбран бот {self.selected.slot} — {self.selected.user.display_name}.', view=self)

    @discord.ui.button(label='Присоединить в войс', emoji='🔊', style=discord.ButtonStyle.primary, row=1)
    async def join_selected(self, interaction, button):
        try:
            bot = self.selected_bot()
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        if not await accept_panel_action(bot, interaction, 'join_selected'):
            return
        await offer_voice_join(interaction, bot)

    @discord.ui.button(label='Отправить от бота', style=discord.ButtonStyle.success, row=1)
    async def send_panel(self, interaction, button):
        try:
            bot = self.selected_bot()
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        if not await accept_panel_action(bot, interaction, 'send_panel'):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await bot.publish_panel(self.guild_id, self.channel_id)
            await interaction.followup.send(f'Панель отправлена от бота {bot.slot}.', ephemeral=True)
        except Exception as exc:
            message = str(exc) if isinstance(exc, RuntimeError) else 'Не удалось отправить панель. Проверьте права выбранного бота.'
            await interaction.followup.send(message, ephemeral=True)

    @discord.ui.button(label='←', style=discord.ButtonStyle.secondary, row=2)
    async def back(self, interaction, button):
        if not await accept_panel_action(self.selected, interaction, 'bot_previous'):
            return
        self.page -= 1
        self.selected = self.candidates[self.page * 25]
        self.fill_options()
        await interaction.response.edit_message(content=f'Выбран бот {self.selected.slot} — {self.selected.user.display_name}.', view=self)

    @discord.ui.button(label='→', style=discord.ButtonStyle.secondary, row=2)
    async def forward(self, interaction, button):
        if not await accept_panel_action(self.selected, interaction, 'bot_next'):
            return
        self.page += 1
        self.selected = self.candidates[self.page * 25]
        self.fill_options()
        await interaction.response.edit_message(content=f'Выбран бот {self.selected.slot} — {self.selected.user.display_name}.', view=self)

class ErrorChannelPicker(PrivateControl):
    def __init__(self, admin, interaction):
        super().__init__(interaction)
        self.admin = admin
        self.bot = admin.selected()
        roles = admin.fleet.settings.bot(self.guild_id, self.bot.slot).get('hidden_role_ids', [])
        self.hidden_roles.default_values = [discord.SelectDefaultValue(id=value, type=discord.SelectDefaultValueType.role) for value in roles if interaction.guild.get_role(value)]
        channel_id = admin.fleet.settings.guild(self.guild_id).get('error_channel_id')
        self.choose.default_values = [discord.SelectDefaultValue(id=channel_id, type=discord.SelectDefaultValueType.channel)] if channel_id and interaction.guild.get_channel(channel_id) else []
        self.hidden_roles.placeholder = f'Скрытые роли передачи голоса · Бот {self.bot.slot}'
        self.profile.label = 'Профиль KapiToshka: ' + ('вкл' if getattr(self.bot.manager, 'paired_search', False) else 'выкл')

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder='Канал для ошибок CMD', channel_types=[discord.ChannelType.text, discord.ChannelType.voice], row=0)
    async def choose(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        permissions = channel.permissions_for(interaction.guild.me) if channel else None
        if not permissions or not permissions.view_channel or not permissions.send_messages:
            await interaction.response.send_message('Бот не может отправлять сообщения в этот канал.', ephemeral=True)
            return
        self.admin.fleet.settings.guild(self.guild_id)['error_channel_id'] = channel.id
        self.choose.default_values = [discord.SelectDefaultValue(id=channel.id, type=discord.SelectDefaultValueType.channel)]
        self.admin.fleet.settings.save()
        await interaction.response.edit_message(content=f'Ошибки CMD → {channel.mention}. Настройка сохранена.\nСкрытые роли ниже относятся к боту {self.bot.slot}; в обычной панели они не показываются.', view=self)
        await self.admin.refresh()

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder='Скрытые роли передачи голоса', min_values=0, max_values=10, row=1)
    async def hidden_roles(self, interaction, select):
        settings = self.admin.fleet.settings.bot(self.guild_id, self.bot.slot)
        settings['hidden_role_ids'] = [role.id for role in select.values if role.id != self.guild_id]
        self.admin.fleet.settings.save()
        self.bot.authorized_speakers = frozenset()
        with self.bot.manager.router.lock:
            self.bot.manager.router.members.clear()
        for output in getattr(self.bot.manager.mixer, 'outputs', ()):
            output.clear()
        await interaction.response.defer()
        await self.bot.refresh_speakers()
        await self.admin.refresh()

    @discord.ui.button(label='Перезапустить мост', style=discord.ButtonStyle.secondary, row=2)
    async def restart(self, interaction, button):
        await self.admin.perform(interaction, 'restart', selected_bot=self.bot)

    @discord.ui.button(label='Отправить панель', style=discord.ButtonStyle.secondary, row=2)
    async def publish(self, interaction, button):
        await self.admin.perform(interaction, 'publish', selected_bot=self.bot)

    @discord.ui.button(label='Профиль KapiToshka', style=discord.ButtonStyle.secondary, row=2)
    async def profile(self, interaction, button):
        await self.admin.profile(interaction, selected_bot=self.bot)

    @discord.ui.button(label='Проверить бота', style=discord.ButtonStyle.success, row=3)
    async def check_bot(self, interaction, button):
        await self.admin.perform(interaction, 'check', selected_bot=self.bot)

    @discord.ui.button(label='Проверить всех', style=discord.ButtonStyle.primary, row=3)
    async def check_all(self, interaction, button):
        await self.admin.perform(interaction, 'check_all', selected_bot=self.bot)


def conversation_timer(leg, *, available=True):
    start = getattr(leg, 'started_at', None)
    if not available or start is None or getattr(leg, 'error', '') or getattr(leg, 'settings_editing', False):
        return '`00:00`'
    elapsed = max(0, int(time.monotonic() - start))
    minutes, seconds = divmod(elapsed, 60)
    return f'`{minutes:02d}:{seconds:02d}`'


def peer_preference_text(leg):
    preferences = getattr(leg, 'peer_preferences', None) or {}
    neutral = {'некто', 'любой', 'любая', 'любые', 'любой возраст', 'не выбрано'}
    def selected(key):
        return [value.strip() for value in preferences.get(key) or []
                if value.strip() and value.strip().casefold() not in neutral]
    genders, ages = selected('gender'), selected('age')
    gender = discord.utils.escape_markdown(', '.join(genders)[:200]) if genders else 'Некто'
    age_labels = [value + ' лет' if re.search(r'\d', value) and not re.search(r'лет|год', value, re.I) else value for value in ages]
    age = ' [' + discord.utils.escape_markdown(', '.join(age_labels)[:200]) + ']' if ages else ''
    return f'Пол/Возраст собеседника: {gender}{age}'


def panel_state_signature(message, embed, view):
    payload = embed.to_dict()
    payload['fields'] = [dict(field) for field in payload.get('fields', [])]
    for field in payload.get('fields', []):
        # Only elapsed call timers are ignored; statuses and filters always get priority.
        field['value'] = re.sub(r' · `\d+:\d{2}`', ' · <elapsed>', field['value'])
    return json.dumps([message.id, payload, view.to_components()], sort_keys=True, ensure_ascii=False)


def panel_timer_deferred(panel, state_signature):
    return (state_signature == getattr(panel, '_last_state_signature', None) and
            time.monotonic() - getattr(panel, '_last_timer_sent', -float('inf')) < 1)


class PanelEditPacer:
    channels = {}

    def __init__(self, channel_id):
        self.channel_id = channel_id
        self.lock = asyncio.Lock()
        self.last_sent = -float('inf')
        self.blocked_until = 0
        self.interval = 1.0
        self.safe_interval = 1.0
        self.quota_interval = 0
        self.last_limit = -float('inf')
        self.last_recovery = -float('inf')
        self.last_report = -float('inf')
        self.successes = 0
        self.network_failures = 0
        self.network_reported = -float('inf')
        self.network_until = 0
        self.tracked = set()
        self.applied = {}

    @classmethod
    def for_message(cls, message):
        channel_id = getattr(getattr(message, 'channel', None), 'id', None)
        author_id = getattr(getattr(message, 'author', None), 'id', None)
        key = (author_id, channel_id) if channel_id is not None else ('message', id(message))
        if key not in cls.channels:
            cls.channels[key] = cls(channel_id)
        pacer = cls.channels[key]
        pacer.tracked.add(message.id)
        return pacer

    def defer(self, retry_after):
        now = time.monotonic()
        self.safe_interval = min(60.0, self.safe_interval * 1.25)
        self.interval = min(60.0, max(6.0, self.interval * 2))
        self.blocked_until = max(self.blocked_until, now + retry_after + .5, now + self.interval)
        self.last_limit = now
        self.successes = 0

    def observe_headers(self, headers):
        try:
            remaining = int(headers.get('X-RateLimit-Remaining', '-1'))
            reset_after = float(headers.get('X-RateLimit-Reset-After', '0'))
        except (TypeError, ValueError):
            return
        if remaining == 0 and math.isfinite(reset_after) and reset_after >= 0:
            self.blocked_until = max(self.blocked_until, time.monotonic() + reset_after + .25)
        elif remaining > 0 and math.isfinite(reset_after) and reset_after >= 0:
            self.quota_interval = reset_after / remaining + .1

    def succeeded(self):
        now = time.monotonic()
        self.successes += 1
        if self.successes >= 2 and now - max(self.last_limit, self.last_recovery) >= 20:
            if now - self.last_limit >= 300 and self.successes >= 8:
                self.safe_interval = max(1.0, self.safe_interval / 1.25)
            elif now - self.last_limit >= 300 and self.safe_interval > 1 and self.interval == self.safe_interval:
                return
            self.interval = max(self.safe_interval, self.interval / 2)
            self.last_recovery = now
            self.successes = 0

    async def edit(self, message, embed, view):
        payload = {'embed': embed.to_dict() if embed is not None else None, 'components': view.to_components()}
        previous = self.applied.get(message.id)
        if previous == payload:
            return True
        kwargs = {'allowed_mentions': discord.AllowedMentions.none()}
        if previous is None or previous['embed'] != payload['embed']:
            if embed is None:
                kwargs.update(content=None, embeds=[], attachments=[])
            else:
                kwargs['embed'] = embed
        if previous is None or previous['components'] != payload['components']:
            kwargs['view'] = view
        try:
            await message.edit(**kwargs)
        except PanelUpdateDeferred:
            return False
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            self.applied.pop(message.id, None)
            self.network_failures += 1
            now = time.monotonic()
            delay = min(30, 5 * 2 ** min(self.network_failures - 1, 3))
            self.network_until = now + delay
            if now - self.network_reported >= 60:
                log.warning('Панель %s: Discord временно недоступен (%s). Последнее состояние сохранено для повторной отправки.', self.channel_id, type(exc).__name__)
                self.network_reported = now
            return False
        if self.network_failures:
            log.info('Панель %s: соединение восстановлено.', self.channel_id)
        self.network_failures = 0
        self.network_until = 0
        self.applied[message.id] = payload
        self.succeeded()
        return True

    def remember(self, message, embed, view):
        self.applied[message.id] = {'embed': embed.to_dict() if embed is not None else None, 'components': view.to_components()}
        self.last_sent = time.monotonic()

    async def wait(self):
        while True:
            now = time.monotonic()
            delay = max(self.blocked_until, self.network_until, self.last_sent + max(self.interval, self.quota_interval)) - now
            if delay <= 0:
                return
            await asyncio.sleep(min(delay, 1 if self.network_failures else 30))


class PanelUpdateDeferred(Exception):
    pass


class PanelHTTPGuard:
    def __init__(self, owner):
        self.owner = owner
        self.origin = 'https://discord.com'
        self.global_until = 0
        self.trace = aiohttp.TraceConfig()
        self.trace.on_request_start.append(self.request_start)
        self.trace.on_request_end.append(self.request_end)

    def is_api(self, url):
        return str(url.origin()) == self.origin and url.path.startswith('/api/')

    def pacer(self, method, url):
        if method != 'PATCH' or not self.is_api(url):
            return None
        match = re.fullmatch(r'/api/v\d+/channels/(\d+)/messages/(\d+)', url.path)
        user = self.owner.user
        if not match or user is None:
            return None
        channel_id, message_id = map(int, match.groups())
        pacer = PanelEditPacer.channels.get((user.id, channel_id))
        return pacer if pacer and message_id in pacer.tracked else None

    async def request_start(self, session, context, params):
        if not self.is_api(params.url):
            return
        pacer = self.pacer(params.method, params.url)
        while True:
            while self.global_until > time.monotonic():
                await asyncio.sleep(min(30, self.global_until - time.monotonic()))
            if pacer:
                await pacer.wait()
            if self.global_until <= time.monotonic():
                return

    async def request_end(self, session, context, params):
        pacer = self.pacer(params.method, params.url)
        response = params.response
        if pacer:
            pacer.last_sent = time.monotonic()
            pacer.observe_headers(response.headers)
        if response.status != 429 or not self.is_api(params.url):
            return
        try:
            data = await response.json()
            retry_after = float(data['retry_after'])
            if not math.isfinite(retry_after) or retry_after < 0 or not response.headers.get('Via'):
                return
        except asyncio.CancelledError:
            response.close()
            raise
        except (ValueError, TypeError, KeyError, aiohttp.ClientError, asyncio.TimeoutError):
            return
        if data.get('global'):
            self.global_until = max(self.global_until, time.monotonic() + retry_after + .5)
            if pacer:
                pacer.defer(retry_after)
            # The SDK must still set and release its own global gate.
            return
        if pacer:
            targets = [pacer]
            if response.headers.get('X-RateLimit-Scope') == 'shared':
                targets = [item for item in PanelEditPacer.channels.values() if item.channel_id == pacer.channel_id]
            for item in targets:
                item.defer(retry_after)
            response.release()
            now = time.monotonic()
            if now - pacer.last_report >= 60:
                pacer.last_report = now
                log.info('Панель %s: Discord ограничил обновления; последнее состояние будет отправлено после паузы.', pacer.channel_id)
            raise PanelUpdateDeferred()


class AdminPanel(discord.ui.View):
    def __init__(self, fleet, guild_id):
        super().__init__(timeout=None)
        self.fleet, self.guild_id = fleet, guild_id
        self.selected_slot = fleet.entries[0][0].slot
        self.message = None
        self.task = None
        self.signature = None
        self.refresh_lock = asyncio.Lock()
        self.changed = asyncio.Event()
        # Discord permits only five buttons in this row. The all-bot check remains
        # available in the existing additional-settings menu.
        self.remove_item(self.all_audio)
        trial_button = discord.ui.Button(label='Доступ и заявки', style=discord.ButtonStyle.success,
                                         custom_id='nekto:admin:trial', row=4)
        trial_button.callback = self.trial_message
        self.add_item(trial_button)
        self.update_options()

    async def trial_message(self, interaction):
        if not await self.fleet.trials.require_manager(interaction):
            return
        from access_applications import AccessAdmin
        view = AccessAdmin(self.fleet.trials, interaction)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    def owner_bot(self):
        return getattr(self.fleet, 'controller', None) or self.fleet.entries[0][0]

    def selected(self):
        return next(bot for bot, _ in self.fleet.entries if bot.slot == self.selected_slot)

    def update_options(self):
        self.choose_bot.options = [discord.SelectOption(label=f'Бот {bot.slot} — {bot.user.display_name if bot.user else "Офлайн"}'[:100], value=str(bot.slot), default=bot.slot == self.selected_slot) for bot, _ in self.fleet.entries]
        roles = self.fleet.settings.bot(self.guild_id, self.selected_slot).get('role_ids', [CONTROL_ROLE_ID])
        self.roles.disabled = self.selected_slot == 4
        if self.roles.disabled:
            roles = self.selected().speaker_roles(self.guild_id)
        guild = self.owner_bot().get_guild(self.guild_id)
        self.roles.default_values = [discord.SelectDefaultValue(id=value, type=discord.SelectDefaultValueType.role) for value in roles if not guild or not hasattr(guild, 'get_role') or guild.get_role(value)]
        settings = self.fleet.settings.bot(self.guild_id, self.selected_slot)
        for widget, channel_id in ((self.voice_channel, settings.get('voice_channel_id')),
                                   (self.panel_channel, self.fleet.settings.panel_destination(self.guild_id, self.selected_slot, self.selected().primary))):
            widget.default_values = [discord.SelectDefaultValue(id=channel_id, type=discord.SelectDefaultValueType.channel)] if channel_id and (not guild or guild.get_channel(channel_id)) else []
        for item, name in ((self.roles, 'roles'), (self.voice_channel, 'voice'), (self.panel_channel, 'panel_channel'), (self.audio, 'audio'), (self.record, 'record'), (self.protection, 'protection')):
            item.custom_id = f'nekto:admin:{name}:{self.selected_slot}'
        self.audio.label = f'Проверить бота {self.selected_slot}'
        bot = self.selected()
        recording = bot.manager.router.recording
        self.record.label = 'Остановить запись' if recording and recording.active else 'Повторить запись' if recording else 'Начать запись'
        self.record.style = discord.ButtonStyle.danger if recording and recording.active else discord.ButtonStyle.success
        protected = self.fleet.settings.bot(self.guild_id, bot.slot).get('empty_voice_protection', False)
        self.protection.label = 'Выключить защиту' if protected else 'Включить защиту'
        self.protection.style = discord.ButtonStyle.success if protected else discord.ButtonStyle.secondary
        self.roles.placeholder = ('Отдельная роль Nekto.me Multi Bot' if self.selected_slot == 4
                                  else f'Роли передачи голоса · Бот {self.selected_slot}')

    async def interaction_check(self, interaction):
        if not interaction.guild or interaction.guild.id != self.guild_id:
            await interaction.response.send_message('Панель другого сервера.', ephemeral=True)
            return False
        if not await require_control(interaction):
            return False
        match = re.fullmatch(r'nekto:admin:(?:roles|voice|panel_channel|audio|record|protection):(\d+)', (interaction.data or {}).get('custom_id', ''))
        if match and int(match.group(1)) != self.selected_slot:
            await interaction.response.send_message('В панели выбран другой бот. Используйте обновлённые кнопки.', ephemeral=True)
            return False
        return True

    async def embed(self):
        embed = discord.Embed(title='KapiToshka · Admin', color=0x5865F2)
        embed.set_footer(text=PROJECT_FOOTER)
        error_channel = self.fleet.settings.guild(self.guild_id).get('error_channel_id')
        embed.description = 'Управление: только владелец сервера\nКанал с ошибками: ' + (f'<#{error_channel}>' if error_channel else 'не выбран')
        for bot, _ in self.fleet.entries:
            manager = bot.manager
            voice = next((vc for vc in bot.voice_clients if vc.is_connected()), None)
            status = '🟢 Онлайн' if bot.is_ready() and not bot.is_closed() else '🔴 Офлайн'
            audio = manager.running and (manager.page_audio or getattr(manager, 'audio_ready', False))
            lines = [f'🤖 Статус: {status}', f'🔊 Войс: {voice.channel.mention if voice else "не подключён"}', f'🎵 Звук: {"🟢 Подключён" if audio and (manager.page_audio or all(manager.routed)) else "🔴 Не подключён"}']
            lines.append(f'🔄 Автопоиск: {"вкл" if any(leg.auto_search for leg in manager.legs) else "выкл"} · 🎧 Наушники: {"выкл" if bot.deafened else "вкл"} · 🎙 Допущено: {len(bot.authorized_speakers)}')
            profile = ('вкл · совместный автопоиск' if all(leg.auto_search for leg in manager.legs) else 'вкл · приостановлен') if getattr(manager, 'paired_search', False) else 'выкл'
            lines.append('👥 Профиль KapiToshka: ' + profile)
            protected = self.fleet.settings.bot(self.guild_id, bot.slot).get('empty_voice_protection', False)
            lines.append('🛡 Защита пустого войса: ' + ('включена' if protected else 'выключена'))
            recording = manager.router.recording
            lines.append('⏺ Запись: ' + ('пауза — нет разговора' if recording and recording.active and getattr(recording, 'paused', False) else
                                         'идёт' if recording and recording.active else 'ошибка' if recording else 'выключена'))
            for index, leg in enumerate(manager.legs):
                timer = conversation_timer(leg, available=manager.running and leg.enabled)
                lines.append(f'{"🔴" if leg.error else "🟢" if leg.started_unix else "🟡"} Собеседник {index + 1}: {(leg.error or leg.state)[:100]} · {timer}')
            settings = self.fleet.settings.bot(self.guild_id, bot.slot)
            role_ids = settings.get('role_ids', [CONTROL_ROLE_ID])
            if bot.slot == 4:
                role_ids = bot.speaker_roles(self.guild_id)
            lines.append('🎙 Роли: ' + (' '.join(f'<@&{value}>' for value in role_ids) or 'никому'))
            hidden = [] if bot.slot == 4 else settings.get('hidden_role_ids', [])
            if hidden:
                lines.append('🔒 Скрытые роли: ' + ' '.join(f'<@&{value}>' for value in hidden))
            channel_id = self.fleet.settings.panel_destination(self.guild_id, bot.slot, bot.primary)
            lines.append('💬 Панель: ' + (f'<#{channel_id}>' if channel_id else 'не выбран'))
            error = manager.last_error or next((leg.audio_error for leg in manager.legs if leg.audio_error), '')
            if error:
                lines.append(f'⚠ {error[:220]}')
            name = f'Бот {bot.slot} — {bot.user.display_name if bot.user else "Офлайн"}'
            embed.add_field(name=('▶ ' if bot.slot == self.selected_slot else '') + name, value='\n'.join(lines)[:1024], inline=False)
        return embed

    async def refresh(self):
        async with self.refresh_lock:
            if not self.message or self.is_finished() or self.owner_bot().stopping:
                return
            pacer = PanelEditPacer.for_message(self.message)
            async with pacer.lock:
                await self._refresh_paced(pacer)

    async def _refresh_paced(self, pacer):
        if not self.message or self.is_finished() or self.owner_bot().stopping:
            return
        if discord_gateway_offline(self.owner_bot()):
            return
        self.update_options()
        embed = await self.embed()
        signature = json.dumps([self.message.id, embed.to_dict(), self.to_components()], sort_keys=True)
        if signature == self.signature:
            return
        if panel_timer_deferred(self, panel_state_signature(self.message, embed, self)):
            return
        await pacer.wait()
        if self.message and not self.is_finished() and not self.owner_bot().stopping and not discord_gateway_offline(self.owner_bot()):
            self.update_options()
            embed = await self.embed()
            signature = json.dumps([self.message.id, embed.to_dict(), self.to_components()], sort_keys=True)
            if signature != self.signature:
                try:
                    if not await pacer.edit(self.message, embed, self):
                        self.signature = None
                        self._last_state_signature = None
                        return
                except discord.NotFound as exc:
                    if exc.code != 10008:
                        raise
                    self.message = None
                    self.stop()
                    if self.fleet.admin_panels.get(self.guild_id) is self:
                        self.fleet.admin_panels.pop(self.guild_id, None)
                        self.fleet.settings.guild(self.guild_id).pop('admin_panel', None)
                        self.fleet.settings.save()
                    return
                finally:
                    pacer.last_sent = time.monotonic()
                self.signature = signature
                self._last_state_signature = panel_state_signature(self.message, embed, self)
                self._last_timer_sent = time.monotonic()

    async def update_loop(self):
        reported = -float('inf')
        try:
            while self.message:
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
                self.changed.clear()
                try:
                    await self.refresh()
                except discord.Forbidden:
                    if time.monotonic() - reported >= 30:
                        log.warning('Admin: нет прав на обновление панели; проверка будет повторена.')
                        reported = time.monotonic()
                    await asyncio.sleep(30)
                except Exception as exc:
                    if time.monotonic() - reported >= 30:
                        log.warning('Admin: обновление будет повторено (%s)', type(exc).__name__)
                        reported = time.monotonic()
                    await asyncio.sleep(1)
        except (asyncio.CancelledError, discord.HTTPException):
            pass
        except Exception as exc:
            if not self.owner_bot().stopping:
                log.warning('Admin: обновление панели (%s)', type(exc).__name__)

    def start_updates(self):
        if self.is_finished() or not self.message:
            return
        if self.task is None or self.task.done():
            if self.task and not self.task.cancelled():
                self.task.exception()
            self.task = asyncio.create_task(self.update_loop())
        self.changed.set()

    def stop_updates(self):
        if self.task:
            self.task.cancel()
        self.stop()

    @discord.ui.select(placeholder='Выберите бота', custom_id='nekto:admin:bot', row=0)
    async def choose_bot(self, interaction, select):
        await interaction.response.defer()
        self.selected_slot = int(select.values[0])
        await self.refresh()

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder='Роли, чей голос передаётся собеседникам', min_values=0, max_values=10, custom_id='nekto:admin:roles', row=1)
    async def roles(self, interaction, select):
        bot = self.selected()
        if bot.slot == 4:
            await interaction.response.send_message('Для Multi Bot используется роль KAPITOSHKA_MULTI_ROLE_ID.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = self.fleet.settings.bot(self.guild_id, bot.slot)
        settings['role_ids'] = [role.id for role in select.values if role.id != self.guild_id]
        self.fleet.settings.save()
        bot.authorized_speakers = frozenset()
        with bot.manager.router.lock:
            bot.manager.router.members.clear()
        for output in getattr(bot.manager.mixer, 'outputs', ()):
            output.clear()
        await bot.refresh_speakers()
        for panel in bot.panels.values():
            panel.changed.set()
        self.changed.set()
        await interaction.followup.send('✅ Роли передачи голоса сохранены.', ephemeral=True)

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder='Голосовой канал выбранного бота', channel_types=[discord.ChannelType.voice], custom_id='nekto:admin:voice', row=2)
    async def voice_channel(self, interaction, select):
        bot = self.selected()
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await bot.join_voice(interaction, select.values[0].id)
            self.fleet.settings.bot(self.guild_id, bot.slot)['voice_channel_id'] = select.values[0].id
            self.fleet.settings.save()
            await interaction.followup.send(f'✅ Готово: бот {bot.slot} подключён к <#{select.values[0].id}>.', ephemeral=True)
            await asyncio.gather(self.refresh(), return_exceptions=True)
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            log.error('Бот %s: подключение к войсу: %s', bot.slot, str(exc)[:1500])
            code = f'Код Discord: {exc.code}.' if isinstance(exc, discord.HTTPException) else ''
            reason = str(exc) if isinstance(exc, RuntimeError) else code or 'Проверьте подключение и права бота.'
            await send_interaction_error(interaction, f'Не удалось подключить бота {bot.slot} к войсу. {reason[:1000]}', deferred=True)

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder='Канал панели выбранного бота', channel_types=[discord.ChannelType.text, discord.ChannelType.voice], custom_id='nekto:admin:panel_channel', row=3)
    async def panel_channel(self, interaction, select):
        slot = self.selected_slot
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = self.fleet.settings.bot(self.guild_id, slot)
        settings.update(panel_channel_id=select.values[0].id, panel_channel_configured=True)
        self.fleet.settings.save()
        await interaction.followup.send(f'✅ Канал панели сохранён: <#{select.values[0].id}>.', ephemeral=True)
        self.changed.set()

    async def perform(self, interaction, action, *, selected_bot=None):
        bot = selected_bot or self.selected()
        if not await accept_panel_action(bot, interaction, 'admin_' + action):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if await reject_deferred_action(bot, interaction):
            return
        try:
            if action == 'publish':
                channel_id = self.fleet.settings.panel_destination(self.guild_id, bot.slot, bot.primary)
                if not channel_id:
                    raise RuntimeError('Выберите канал панели.')
                await bot.publish_panel(self.guild_id, channel_id)
                failures = []
            else:
                bots = [candidate for candidate, _ in self.fleet.entries] if action in ('all', 'check_all') else [bot]
                if action in ('check', 'check_all'):
                    failures = await self.fleet.recheck(bots)
                else:
                    failures = await self.fleet.reconnect(bots, restart=action == 'restart')
            success = '✅ Проверены вкладки, звук и Discord. Окна браузеров сохранены.' if action in ('check', 'check_all') else '✅ Готово.'
            if failures:
                detail = '\n'.join(dict.fromkeys(failures))[:1750]
                log.warning('Бот %s: операция %s: %s', bot.slot, action, detail)
                message = 'Проверка обнаружила проблемы.\n' + detail if action in ('check', 'check_all') else PANEL_ACTION_FAILED
            else:
                message = success
            await interaction.followup.send(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            await asyncio.gather(self.refresh(), return_exceptions=True)
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            log.error('Бот %s: операция %s: %s', bot.slot, action, str(exc)[:1500])
            await send_interaction_error(interaction, deferred=True)

    @discord.ui.button(label='Проверить бота', custom_id='nekto:admin:audio', style=discord.ButtonStyle.success, row=4)
    async def audio(self, interaction, button):
        await self.perform(interaction, 'check')

    @discord.ui.button(label='Проверить всех', custom_id='nekto:admin:all', style=discord.ButtonStyle.primary, row=4)
    async def all_audio(self, interaction, button):
        await self.perform(interaction, 'check_all')

    @discord.ui.button(label='Начать запись', custom_id='nekto:admin:record', style=discord.ButtonStyle.success, row=4)
    async def record(self, interaction, button):
        bot = self.selected()
        if not await accept_panel_action(bot, interaction, 'admin_record'):
            return
        await interaction.response.defer(ephemeral=True)
        if await reject_deferred_action(bot, interaction):
            return
        try:
            async with bot.operation_lock:
                recording = bot.manager.router.recording
                stopping = recording is not None and recording.active
                path = await bot.stop_recording() if stopping else await bot.start_recording()
        except Exception as exc:
            log.error('Бот %s: запись: %s', bot.slot, str(exc)[:1500])
            try:
                await interaction.followup.send(PANEL_ACTION_FAILED, ephemeral=True)
            except discord.HTTPException:
                pass
            await asyncio.gather(self.refresh(), return_exceptions=True)
            return
        try:
            if stopping:
                message = f'✅ Запись сохранена: {path.name}'
                if path.stat().st_size <= interaction.guild.filesize_limit:
                    attachment = discord.File(path)
                    try:
                        await interaction.followup.send(message, file=attachment, ephemeral=True)
                    finally:
                        attachment.close()
                else:
                    await interaction.followup.send(message + '\nФайл находится в папке recordings проекта; он превышает лимит вложений Discord.', ephemeral=True)
            else:
                await interaction.followup.send(f'✅ Запись бота {bot.slot} включена: {path.name}\nСобеседники и люди в войсе записываются в один файл. Без разговора запись на паузе.', ephemeral=True)
        except Exception as exc:
            log.warning('Бот %s: запись %s; не удалось отправить уведомление Discord (%s). Файл: %s',
                        bot.slot, 'сохранена' if stopping else 'начата', type(exc).__name__, path.name)
            if stopping:
                try:
                    await interaction.followup.send(f'✅ Запись сохранена: {path.name}\nНе удалось отправить вложение. Файл находится в папке recordings проекта.', ephemeral=True)
                except discord.HTTPException:
                    pass
        finally:
            await asyncio.gather(self.refresh(), return_exceptions=True)

    @discord.ui.button(label='Включить защиту', custom_id='nekto:admin:protection', style=discord.ButtonStyle.secondary, row=4)
    async def protection(self, interaction, button):
        bot = self.selected()
        if not await accept_panel_action(bot, interaction, 'admin_protection'):
            return
        await interaction.response.defer(ephemeral=True)
        settings = self.fleet.settings.bot(self.guild_id, bot.slot)
        enabled = not settings.get('empty_voice_protection', False)
        settings['empty_voice_protection'] = enabled
        self.fleet.settings.save()
        if enabled:
            await bot.enforce_empty_voice_protection(self.guild_id)
        else:
            bot.protection_stop_pending = False
        await interaction.followup.send(f'✅ Защита бота {bot.slot} ' + ('включена: без людей в войсе автопоиск выключается, поиск и звонки завершаются.' if enabled else 'выключена.'), ephemeral=True)
        await asyncio.gather(self.refresh(), return_exceptions=True)

    async def profile(self, interaction, *, selected_bot=None):
        bot = selected_bot or self.selected()
        if not await accept_panel_action(bot, interaction, 'admin_profile'):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            async with bot.operation_lock:
                enabled = not getattr(bot.manager, 'paired_search', False)
                bot.manager.set_paired_search(enabled)
                bot.save_state()
            await interaction.followup.send('✅ Профиль KapiToshka включён: если один собеседник завершит разговор, второй звонок завершится и начнётся поиск обоих. Выключение автопоиска приостанавливает профиль.' if enabled else '✅ Профиль KapiToshka выключен. Собеседники переключаются независимо.', ephemeral=True)
            await asyncio.gather(self.refresh(), *(panel.refresh() for panel in bot.panels.values()), return_exceptions=True)
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            log.error('Бот %s: профиль KapiToshka: %s', bot.slot, str(exc) or type(exc).__name__)
            await send_interaction_error(interaction, deferred=True)

    @discord.ui.button(label='Доп. настройки', custom_id='nekto:admin:errors', style=discord.ButtonStyle.secondary, row=4)
    async def errors(self, interaction, button):
        if not await accept_panel_action(self.selected(), interaction, 'admin_errors'):
            return
        await interaction.response.send_message(f'Канал ошибок — общий для сервера. Скрытые роли — для бота {self.selected_slot}; его голосовой доступ суммируется с обычными ролями, а в обычной панели эти роли не показываются.', view=ErrorChannelPicker(self, interaction), ephemeral=True)

    async def on_error(self, interaction, error, item):
        if interaction_reply_expired(error):
            log.debug('Admin: ответ Discord недоступен (код %s).', error.code)
            return
        log.error('Admin: ошибка кнопки (%s, код Discord %s)', type(error).__name__, getattr(error, 'code', '—'))
        await send_interaction_error(interaction)


class PartnerSettings(discord.ui.View):
    def __init__(self, bot, index, owner, groups):
        super().__init__(timeout=180)
        self.bot, self.index, self.owner = bot, index, owner
        self.revision = bot.manager.legs[index].settings_revision
        self.values = {}
        self.selects = {}
        labels = {'my_gender': f'Пол профиля в браузере {index + 1}', 'peer_gender': 'Пол искомого собеседника', 'my_age': f'Возраст профиля в браузере {index + 1}', 'peer_age': 'Возраст искомого собеседника — можно несколько'}
        self.heading = f'Настройки браузера {index + 1}\nПрофиль — данные этой сессии Nekto.me. Искомый собеседник — кого искать.'
        for row, (key, placeholder) in enumerate(labels.items()):
            rows = groups[key]
            selected = [option['label'] for option in rows if option['selected']]
            self.values[key] = selected
            options = [discord.SelectOption(label=option['label'], value=option['label'], default=option['selected']) for option in rows]
            if key == 'my_age':
                options.insert(0, discord.SelectOption(label='Не выбран', value='__unset__', default=not selected))
            if not options:
                options = [discord.SelectOption(label='Недоступно', value='__unset__')]
            select = discord.ui.Select(placeholder=placeholder, options=options, row=row,
                                       min_values=0 if key == 'peer_age' else 1,
                                       max_values=len(options) if key == 'peer_age' else 1,
                                       disabled=key != 'my_gender' and self.values.get('my_gender') == ['Некто'])
            async def changed(interaction, setting=key, widget=select):
                self.values[setting] = [value for value in widget.values if value != '__unset__']
                for option in widget.options:
                    option.default = option.value in widget.values
                if setting == 'my_gender':
                    for name, control in self.selects.items():
                        if name != 'my_gender':
                            control.disabled = self.values['my_gender'] == ['Некто']
                await interaction.response.edit_message(content=self.heading, view=self)
            select.callback = changed
            self.selects[key] = select
            self.add_item(select)

    async def interaction_check(self, interaction):
        if self.revision != self.bot.manager.legs[self.index].settings_revision:
            await interaction.response.send_message('Открыто новое меню настроек. Используйте его.', ephemeral=True)
            return False
        if interaction.user.id != self.owner:
            await interaction.response.send_message('Это окно настроек принадлежит другому пользователю.', ephemeral=True)
            return False
        error = self.bot.check_voice(interaction, connected=True, public_panel=True)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return False
        return True

    async def release(self):
        leg = self.bot.manager.legs[self.index]
        if leg.settings_revision == self.revision:
            leg.settings_editing = False
            if leg.state == 'Настройка':
                leg.state = 'Ожидание звонка'
            await asyncio.gather(*(panel.refresh() for panel in getattr(self.bot, 'panels', {}).values()), return_exceptions=True)

    async def on_timeout(self):
        await self.release()

    @discord.ui.button(label='Подтвердить', style=discord.ButtonStyle.success, row=4)
    async def confirm(self, interaction, button):
        if self.values['my_gender'] != ['Некто'] and not self.values['my_age']:
            await interaction.response.send_message(f'Выберите возраст профиля в браузере {self.index + 1}.', ephemeral=True)
            return
        if not await accept_panel_action(self.bot, interaction, f'confirm_settings_{self.index}'):
            return
        await interaction.response.defer()
        if await reject_deferred_action(self.bot, interaction):
            return
        try:
            async with self.bot.operation_lock:
                if self.revision != self.bot.manager.legs[self.index].settings_revision:
                    raise RuntimeError('Открыто новое меню настроек. Используйте его.')
                error = self.bot.check_voice(interaction, connected=True, public_panel=True)
                if error:
                    raise RuntimeError(error)
                values = {key: list(value) for key, value in self.values.items()}
                applied = await self.bot.manager.apply_settings(self.index, values)
            await self.release()
            self.stop()
            await interaction.edit_original_response(content='Настройки применены.' if applied else 'Настройки сохранены. Применим перед следующим поиском.', view=None)
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            log.warning('Бот %s: настройки собеседника %s: %s', getattr(self.bot, 'slot', '?'), self.index + 1, str(exc) or type(exc).__name__)
            await send_interaction_error(interaction, deferred=True)

    @discord.ui.button(label='Отмена', style=discord.ButtonStyle.secondary, row=4)
    async def cancel(self, interaction, button):
        if not await accept_panel_action(self.bot, interaction, f'cancel_settings_{self.index}'):
            return
        await interaction.response.defer()
        await self.release()
        self.stop()
        await interaction.edit_original_response(content='Настройка отменена.', view=None)


MULTI_PANEL_TITLE = 'Forgotten · Nekto.me Multi Bot'


class MultiControlLayout(discord.ui.LayoutView):
    def __init__(self, panel):
        super().__init__(timeout=None)
        self.panel = panel

    async def interaction_check(self, interaction):
        return await self.panel.interaction_check(interaction)

    async def on_error(self, interaction, error, item):
        await self.panel.on_error(interaction, error, item)


class ControlPanel(discord.ui.View):

    def __init__(self, bot: BridgeBot, guild_id=None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.guild_id = guild_id or bot.bridge_guild_id
        self.message: discord.Message | None = None
        self.update_task: asyncio.Task | None = None
        self.refresh_lock = asyncio.Lock()
        self.changed = asyncio.Event()
        self.last_signature = None
        self.layout = None
        if getattr(getattr(bot, 'manager', None), 'browser_count', None) == 5:
            self.build_multi_controls()

    @property
    def message_view(self):
        return self.layout if self.layout is not None else self

    def build_multi_controls(self):
        self.clear_items()
        self.layout = MultiControlLayout(self)
        self.status_text = discord.ui.TextDisplay(f'## {MULTI_PANEL_TITLE}')
        self.layout.add_item(self.status_text)
        self.multi_buttons = {}
        actions = (
            ('search', 'Поиск', '🔍', discord.ButtonStyle.success),
            ('skip', 'Skip', '⏭️', discord.ButtonStyle.primary),
            ('disconnect', 'Отключить', '⏹️', discord.ButtonStyle.danger),
            ('settings', 'Настройки', '⚙️', discord.ButtonStyle.secondary),
        )
        for action, label, emoji, style in actions:
            row = discord.ui.ActionRow()
            for index in range(5):
                key = f'{action}_{index}'
                button = discord.ui.Button(label=f'{label} {index + 1}', emoji=emoji, style=style, custom_id=f'nekto:multi:{key}')
                async def callback(interaction, key=key, index=index):
                    if key.startswith('settings_'):
                        await self.open_settings(interaction, index)
                    else:
                        await self.execute(interaction, key)
                button.callback = callback
                row.add_item(button)
                self.multi_buttons[key] = button
            self.layout.add_item(row)
        for group in (
            (('search_all', 'Поиск всех', '🔍', discord.ButtonStyle.success),
             ('skip_all', 'Skip всех', '⏭️', discord.ButtonStyle.primary),
             ('disconnect_all', 'Отключить всех', '⏹️', discord.ButtonStyle.danger)),
            (('auto_all', 'Автопоиск', '🔄', discord.ButtonStyle.primary),
             ('connect_audio', 'Переподключить звук', '🔊', discord.ButtonStyle.primary),
             ('monitor', 'Наушники', '🎧', discord.ButtonStyle.secondary),
             ('join', 'Подключить к войсу', '🎙️', discord.ButtonStyle.success)),
        ):
            row = discord.ui.ActionRow()
            for key, label, emoji, style in group:
                button = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f'nekto:multi:{key}')
                async def callback(interaction, key=key):
                    if key == 'join':
                        await offer_voice_join(interaction, self.bot)
                    else:
                        await self.execute(interaction, key)
                button.callback = callback
                row.add_item(button)
                self.multi_buttons[key] = button
            self.layout.add_item(row)

    def stop(self):
        if self.layout is not None:
            self.layout.stop()
        super().stop()

    def stop_updates(self) -> None:
        self.stop()
        if self.update_task:
            self.update_task.cancel()

    async def embed(self) -> discord.Embed:
        manager = self.bot.manager
        result = discord.Embed(title=MULTI_PANEL_TITLE if self.layout is not None else 'Forgotten', color=5763719)
        result.set_footer(text=PROJECT_FOOTER)
        if self.bot.user:
            result.set_author(name=f'Бот {self.bot.slot} — {self.bot.user.display_name}')
        settings = self.bot.fleet.settings.bot(self.guild_id, self.bot.slot) if self.bot.fleet and self.guild_id else {}
        roles = settings.get('role_ids', [CONTROL_ROLE_ID])
        if manager.browser_count == 5:
            roles = self.bot.speaker_roles(self.guild_id)
        role_mentions = ' '.join(f'<@&{role}>' for role in roles) if roles else 'публичные роли не назначены'
        result.description = (f'🎙 **Голос передаётся при наличии любой роли:** {role_mentions}\n'
                              'Без разрешённой роли ваш голос не передаётся.')
        for index, leg in enumerate(manager.legs):
            if not manager.running or not leg.enabled:
                state, icon = 'Отключён', '🔴'
            elif leg.error == CAPTCHA_REQUIRED:
                state, icon = captcha_panel_status(leg), '🟡'
            elif leg.error:
                state, icon = leg.error, '🔴'
            elif leg.settings_editing:
                state, icon = 'Настройка', '⚙️'
            elif manager.site_controls:
                state = leg.state[:1].upper() + leg.state[1:]
                icon = '🟢' if leg.started_at else '🟡'
            else:
                state = 'Ожидание звонка'
                icon = '🟡'
            timer = conversation_timer(leg, available=manager.running and leg.enabled)
            state_text = state[:300] if self.layout is not None else state
            value = f'{peer_preference_text(leg)}\nСтатус: {icon} {state_text} · {timer}'
            result.add_field(name=f'Собеседник {index + 1}', value=value, inline=manager.browser_count < 5)
        voice = next((vc for vc in self.bot.voice_clients if voice_transport_ready(vc)), None)
        channel = ('Восстанавливается…' if discord_gateway_offline(self.bot) else voice.channel.mention if voice
                   else 'Восстанавливается…' if self.bot.voice_reconnecting else '—')
        auto_enabled = sum(leg.auto_search and leg.enabled for leg in manager.legs)
        auto_status = ('🔴 Выключен' if not auto_enabled else '🟢 Включён' if auto_enabled == len(manager.legs)
                       else f'🟡 Включён частично ({auto_enabled}/{len(manager.legs)})')
        ears = 'выключены' if self.bot.deafened else 'включены'
        discord_status = f'🔊 Активный войс: {channel}\n🎧 Наушники: {"🔴" if self.bot.deafened else "🟢"} {ears.capitalize()}\n🔄 Автопоиск: {auto_status}'
        result.add_field(name='Статус:', value=discord_status, inline=False)
        if any(leg.audio_error for leg in manager.legs):
            result.description += '\n⚠️ Ошибка подключения звука.'
        self.monitor.label = 'Включить наушники' if self.bot.deafened else 'Выключить наушники'
        self.monitor.emoji = '🔴' if self.bot.deafened else '🎧'
        self.auto_all.label = 'Автопоиск: вкл' if any(leg.auto_search for leg in manager.legs) else 'Автопоиск: выкл'
        self.auto_all.emoji = None
        self.auto_all.style = discord.ButtonStyle.success if any(leg.auto_search for leg in manager.legs) else discord.ButtonStyle.danger
        for button in (self.search_one, self.search_two, self.search_all, self.skip_one, self.skip_two, self.skip_all, self.disconnect_one, self.disconnect_two, self.disconnect_all, self.auto_all, self.settings_one, self.settings_two):
            button.disabled = not manager.site_controls
        for button in (self.settings_one, self.settings_two):
            button.disabled = not manager.site_controls
        if self.layout is not None:
            for action, button in self.multi_buttons.items():
                if action.startswith(('search_', 'skip_', 'disconnect_', 'settings_', 'auto_')):
                    button.disabled = not manager.site_controls
            self.multi_buttons['auto_all'].label = self.auto_all.label
            self.multi_buttons['auto_all'].style = self.auto_all.style
            self.multi_buttons['monitor'].label = self.monitor.label
            self.status_text.content = '\n\n'.join(
                [f'## {result.title}', result.description] + [f'**{field.name}**\n{field.value}' for field in result.fields]
                + [f'-# [{PROJECT_NAME}]({PROJECT_URL})'])
        if manager.browser_count == 1:
            for button in (self.search_two, self.skip_two, self.disconnect_two, self.settings_two):
                button.disabled = True
        return result

    async def refresh(self) -> None:
        async with self.refresh_lock:
            if not self.message or self.is_finished() or self.bot.stopping:
                return
            pacer = PanelEditPacer.for_message(self.message)
            async with pacer.lock:
                await self._refresh_paced(pacer)

    async def _refresh_paced(self, pacer) -> None:
        if not self.message or self.is_finished() or self.bot.stopping:
            return
        if discord_gateway_offline(self.bot):
            return
        embed = await self.embed()
        signature = json.dumps({'message': self.message.id, 'embed': embed.to_dict(), 'view': self.to_components()}, sort_keys=True, ensure_ascii=False)
        if signature == self.last_signature:
            return
        if panel_timer_deferred(self, panel_state_signature(self.message, embed, self)):
            return
        await pacer.wait()
        if self.message and not self.is_finished() and not self.bot.stopping and not discord_gateway_offline(self.bot):
            embed = await self.embed()
            signature = json.dumps({'message': self.message.id, 'embed': embed.to_dict(), 'view': self.to_components()}, sort_keys=True, ensure_ascii=False)
            if signature == self.last_signature:
                return
            try:
                if not await pacer.edit(self.message, embed if self.layout is None else None, self.message_view):
                    self.last_signature = None
                    self._last_state_signature = None
                    return
            except discord.NotFound as exc:
                if exc.code != 10008:
                    raise
                self.message = None
                self.stop()
                if self.bot.panels.get(self.guild_id) is self:
                    getattr(self.bot, 'saved_panels', {}).pop(str(self.guild_id), None)
                    self.bot.panels.pop(self.guild_id, None)
                    self.bot.save_state()
                return
            finally:
                pacer.last_sent = time.monotonic()
            self.last_signature = signature
            self._last_state_signature = panel_state_signature(self.message, embed, self)
            self._last_timer_sent = time.monotonic()

    async def update_loop(self) -> None:
        reported = -float('inf')
        try:
            while not self.bot.is_closed() and self.message:
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
                self.changed.clear()
                try:
                    await self.refresh()
                except (discord.NotFound, discord.Forbidden):
                    self.stop()
                    break
                except Exception as exc:
                    if time.monotonic() - reported >= 30:
                        log.warning('Панель: обновление будет повторено (%s)', type(exc).__name__)
                        reported = time.monotonic()
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass
        except discord.HTTPException as exc:
            log.warning('Panel update ended (%s)', type(exc).__name__)
        except Exception as exc:
            log.warning('Panel status failed (%s)', type(exc).__name__)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        error = self.bot.check_voice(interaction, connected=True, public_panel=True)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return False
        return True

    async def accept_button(self, interaction, action):
        error = self.bot.check_voice(interaction, connected=True, public_panel=True)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return False
        return await accept_panel_action(self.bot, interaction, action)

    async def execute(self, interaction: discord.Interaction, action: str) -> None:
        manager = self.bot.manager
        if not await self.accept_button(interaction, action):
            return
        await interaction.response.defer()
        if await reject_deferred_action(self.bot, interaction):
            return
        try:
            async with self.bot.operation_lock:
                error = self.bot.check_voice(interaction, connected=True, public_panel=True)
                if error:
                    await interaction.followup.send(error, ephemeral=True)
                    return
                manager = self.bot.manager
                site_action = action.startswith(('search_', 'skip_', 'disconnect_')) or action == 'auto_all'
                if site_action and not manager.site_controls:
                    raise RuntimeError('Для кнопок поиска нужно подключённое управление браузером через Python. Проверьте окно браузера.')
                if action.startswith(('search_', 'skip_')) or action == 'connect_audio':
                    if self.bot.bridge_guild_id is None:
                        self.bot.bridge_guild_id = interaction.guild.id
                    try:
                        await manager.start()
                    except Exception:
                        if not any((vc.is_connected() for vc in self.bot.voice_clients)) and (not manager.running):
                            self.bot.bridge_guild_id = None
                        raise
                    voice = next((vc for vc in self.bot.voice_clients if vc.is_connected()), None)
                    if voice:
                        self.bot.ensure_voice_audio(voice)
                if action == 'connect_audio':
                    await manager.connect_audio()
                    self.bot.ensure_voice_audio(voice)
                elif action.startswith(('search_', 'skip_')):
                    indices = range(manager.browser_count) if action.endswith('_all') else (int(action[-1]),)
                    if any(manager.legs[index].settings_editing for index in indices):
                        await interaction.followup.send('Сначала подтвердите или отмените открытые настройки.', ephemeral=True)
                        return
                    for index in indices:
                        if not manager.legs[index].enabled:
                            await manager.set_leg_enabled(index, True)
                    operation = manager.next_partner if action.startswith('skip_') else manager.find_partner
                    outcomes = await asyncio.gather(*(operation(i) for i in indices), return_exceptions=True)
                    self.check_outcomes(indices, outcomes)
                elif action.startswith('disconnect_'):
                    indices = range(manager.browser_count) if action == 'disconnect_all' else (int(action[-1]),)
                    outcomes = await asyncio.gather(*(manager.disconnect_partner(i) for i in indices), return_exceptions=True)
                    self.check_outcomes(indices, outcomes)
                elif action == 'auto_all':
                    enabled = not all(leg.auto_search for leg in manager.legs[:manager.browser_count])
                    if enabled and any(leg.settings_editing for leg in manager.legs):
                        await interaction.followup.send('Сначала подтвердите или отмените открытые настройки.', ephemeral=True)
                        return
                    if enabled:
                        if not manager.running:
                            raise RuntimeError('Браузеры не запущены. Проверьте бота в админ-панели.')
                        for index in range(manager.browser_count):
                            if index >= len(manager.pages) or getattr(getattr(manager.pages[index], 'websocket', None), 'closed', False):
                                raise RuntimeError(f'Собеседник {index + 1}: браузер закрыт или связь потеряна. Проверьте бота в админ-панели.')
                            attention = await manager._attention(manager.pages[index])
                            if attention:
                                feedback = browser_action_feedback(RuntimeError(attention))
                                if feedback:
                                    raise PanelBrowserFeedback(attention, f'Собеседник {index + 1}: {feedback}', unexpected=False)
                                raise RuntimeError(f'Собеседник {index + 1}: {attention}.')
                            if manager.legs[index].waiting_after_captcha:
                                raise PanelBrowserFeedback(SEARCH_AFTER_CAPTCHA, f'Собеседник {index + 1}: {SEARCH_AFTER_CAPTCHA}', unexpected=False)
                    for index in range(manager.browser_count):
                        manager.set_auto_search(index, enabled)
                elif action == 'monitor':
                    voice = next((vc for vc in self.bot.voice_clients if vc.is_connected()), None)
                    if voice is None or not voice.is_connected():
                        raise RuntimeError('Сначала вызовите /подключить.')
                    member = voice.guild.me
                    if not voice.channel.permissions_for(member).deafen_members:
                        await interaction.followup.send('Боту нужно право «Отключать участникам звук» (Deafen Members) в голосовом канале.', ephemeral=True)
                        return
                    deafened = not self.bot.deafened
                    await member.edit(deafen=deafened)
                    if member.voice and member.voice.self_deaf:
                        await voice.guild.change_voice_state(channel=voice.channel, self_deaf=False)
                    self.bot.deafened = deafened
                    manager.set_microphone(not deafened)
                self.bot.save_state()
            self.changed.set()
            if action == 'auto_all':
                try:
                    await interaction.followup.send('✅ Автопоиск ' + ('включён.' if enabled else 'выключен.'), ephemeral=True)
                except discord.HTTPException:
                    log.warning('Бот %s: автопоиск переключён; подтверждение Discord не доставлено.', self.bot.slot)
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            self.changed.set()
            if not isinstance(exc, PanelBrowserFeedback) or exc.unexpected:
                log.warning('Бот %s: действие %s: %s', self.bot.slot, action, str(exc) or type(exc).__name__)
            message = exc.user_message if isinstance(exc, PanelBrowserFeedback) else PANEL_ACTION_FAILED
            await send_interaction_error(interaction, message, deferred=True)

    @staticmethod
    def check_outcomes(indices, outcomes):
        failures = []
        feedback = []
        unexpected = False
        completed = []
        for index, outcome in zip(indices, outcomes):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException):
                failures.append(f'Собеседник {index + 1}: {str(outcome) or type(outcome).__name__}')
                message = browser_action_feedback(outcome)
                if message is None:
                    unexpected = True
                feedback.append(f'Собеседник {index + 1}: {message or PANEL_ACTION_FAILED}')
            else:
                completed.append(str(index + 1))
        if failures:
            suffix = ''
            if completed:
                suffix = '\nВыполнено для собеседника: ' + ', '.join(completed) + '.'
            raise PanelBrowserFeedback('\n'.join(failures) + suffix, '\n'.join(feedback) + suffix, unexpected=unexpected)

    @discord.ui.button(label='Поиск 1', custom_id='nekto:search_0', emoji='🟢', style=discord.ButtonStyle.secondary, row=0)
    async def search_one(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'search_0')

    @discord.ui.button(label='Поиск 2', custom_id='nekto:search_1', emoji='🟢', style=discord.ButtonStyle.secondary, row=0)
    async def search_two(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'search_1')

    @discord.ui.button(label='Поиск всех', custom_id='nekto:search_all', emoji='🟢', style=discord.ButtonStyle.secondary, row=0)
    async def search_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'search_all')

    @discord.ui.button(label='Skip 1', custom_id='nekto:skip_0', emoji='⏭️', style=discord.ButtonStyle.secondary, row=1)
    async def skip_one(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'skip_0')

    @discord.ui.button(label='Skip 2', custom_id='nekto:skip_1', emoji='⏭️', style=discord.ButtonStyle.secondary, row=1)
    async def skip_two(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'skip_1')

    @discord.ui.button(label='Skip обоих', custom_id='nekto:skip_all', emoji='⏭️', style=discord.ButtonStyle.secondary, row=1)
    async def skip_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'skip_all')

    @discord.ui.button(label='Отключить 1', custom_id='nekto:disconnect_0', emoji='🟢', style=discord.ButtonStyle.secondary, row=2)
    async def disconnect_one(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'disconnect_0')

    @discord.ui.button(label='Отключить 2', custom_id='nekto:disconnect_1', emoji='🟢', style=discord.ButtonStyle.secondary, row=2)
    async def disconnect_two(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'disconnect_1')

    @discord.ui.button(label='Отключить всех', custom_id='nekto:disconnect_all', emoji='🟢', style=discord.ButtonStyle.secondary, row=2)
    async def disconnect_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'disconnect_all')

    async def open_settings(self, interaction, index):
        if not await self.accept_button(interaction, f'settings_{index}'):
            return
        await interaction.response.defer(ephemeral=True)
        if await reject_deferred_action(self.bot, interaction):
            return
        manager = self.bot.manager
        if not manager.site_controls or not manager.running:
            await interaction.followup.send('Для настроек нужен запущенный браузер с управлением через Python.', ephemeral=True)
            return
        try:
            async with self.bot.operation_lock:
                error = self.bot.check_voice(interaction, connected=True, public_panel=True)
                if error:
                    await interaction.followup.send(error, ephemeral=True)
                    return
                async with manager.action_locks[index]:
                    reason = await manager.settings_block_reason(index)
                    if reason:
                        await interaction.followup.send(CAPTCHA_WAITING if reason == CAPTCHA_REQUIRED else reason, ephemeral=True)
                        return
                    groups = await asyncio.wait_for(manager.prepare_settings(index), timeout=6)
                    leg = manager.legs[index]
                    view = PartnerSettings(self.bot, index, interaction.user.id, groups)
                    leg.settings_revision += 1
                    view.revision = leg.settings_revision
                    leg.settings_editing = True
                    leg.state = 'Настройка'
                    self.changed.set()
            try:
                await interaction.followup.send(view.heading, view=view, ephemeral=True)
            except BaseException:
                await view.release()
                view.stop()
                raise
        except Exception as exc:
            if interaction_reply_expired(exc):
                return
            log.warning('Бот %s: настройки браузера %s (%s): %s', self.bot.slot, index + 1, type(exc).__name__, exc)
            message = str(exc)
            if isinstance(exc, TimeoutError):
                message = 'Браузер не ответил вовремя. Повторите попытку.'
            elif message == CAPTCHA_REQUIRED:
                message = CAPTCHA_WAITING
            elif message in ('Бан', 'Настройки доступны после завершения разговора и остановки поиска.',
                             'Дождитесь загрузки настроек в браузере и повторите нажатие.'):
                pass
            elif isinstance(exc, WorkerCommandError):
                message = 'Не удалось открыть настройки браузера. Проверьте окно и повторите попытку.'
            else:
                message = PANEL_ACTION_FAILED
            await send_interaction_error(interaction, message, deferred=True)

    @discord.ui.button(label='Настройки 1', custom_id='nekto:settings_0', emoji='⚙️', style=discord.ButtonStyle.secondary, row=3)
    async def settings_one(self, interaction, button):
        await self.open_settings(interaction, 0)

    @discord.ui.button(label='Настройки 2', custom_id='nekto:settings_1', emoji='⚙️', style=discord.ButtonStyle.secondary, row=3)
    async def settings_two(self, interaction, button):
        await self.open_settings(interaction, 1)

    async def connect_browsers(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'connect_audio')

    @discord.ui.button(label='Выключить наушники', custom_id='nekto:deafen', emoji='🎧', style=discord.ButtonStyle.secondary, row=3)
    async def monitor(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'monitor')

    @discord.ui.button(label='Автопоиск: выкл', custom_id='nekto:auto_all', style=discord.ButtonStyle.danger, row=4)
    async def auto_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.execute(interaction, 'auto_all')

    async def join_channel(self, interaction, button):
        await offer_voice_join(interaction, self.bot)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        if interaction_reply_expired(error):
            log.debug('Панель: ответ Discord недоступен (код %s).', error.code)
            return
        log.warning('Panel callback failed (%s, Discord code %s)', type(error).__name__, getattr(error, 'code', '—'))
        await send_interaction_error(interaction)

def create_bot(manager: Any, *, slot=1, primary=True) -> BridgeBot:
    bot = BridgeBot(manager, slot=slot, primary=primary)

    def gateway_restored():
        was_disconnected = bot.gateway_disconnected
        bot.gateway_disconnected = False
        if was_disconnected:
            if not bot.voice_failures:
                bot.voice_retry_at = 0
            if bot.user:
                for key, pacer in PanelEditPacer.channels.items():
                    if key[0] == bot.user.id:
                        # Reconnect wakes network retries; Discord rate-limit deadlines remain intact.
                        pacer.network_until = 0
            print(f'[OK] Бот {bot.slot}: соединение с Discord восстановлено.', flush=True)
        for panel in bot.panels.values():
            panel.changed.set()
        if bot.fleet and bot.primary:
            for panel in getattr(bot.fleet, 'admin_panels', {}).values():
                panel.changed.set()

    @bot.event
    async def on_disconnect():
        if bot.stopping or bot.gateway_disconnected:
            return
        bot.gateway_disconnected = True
        bot.voice_reconnecting = True
        bot.speaker_refresh_generation = getattr(bot, 'speaker_refresh_generation', 0) + 1
        bot.authorized_speakers = frozenset()
        with manager.router.lock:
            manager.router.members.clear()
        for panel in bot.panels.values():
            panel.changed.set()

    @bot.event
    async def on_resumed():
        gateway_restored()

    @bot.event
    async def on_ready():
        gateway_restored()
        if bot.primary and bot.fleet and getattr(bot.fleet, 'trials', None):
            bot.fleet.trials.start()
        if bot.startup_done or bot.stopping:
            return
        current = asyncio.current_task()
        if bot.ready_task and not bot.ready_task.done():
            return
        bot.ready_task = current
        manager.session_label = f'Бот {bot.slot} — {bot.user.display_name}'
        print(f'[OK] {manager.session_label} онлайн.', flush=True)
        if bot.primary:
            print('- Обновляем команды основного бота...', flush=True)
        attempts = 0
        try:
            while not bot.stopping:
                try:
                    for guild in bot.guilds:
                        await bot.sync_server(guild)
                    if bot.primary and not manager.running:
                        await manager.start()
                    if not getattr(bot, '_public_panels_restored', False):
                        async with bot.operation_lock:
                            await bot.restore_panels()
                        bot._public_panels_restored = True
                    if not bot.speaker_task or bot.speaker_task.done():
                        bot.speaker_task = asyncio.create_task(bot.watch_speakers())
                    if not getattr(bot, '_startup_voice_restored', False):
                        async with bot.operation_lock:
                            await bot.restore_voice()
                        bot._startup_voice_restored = True
                    if bot.fleet:
                        if bot.primary and not getattr(bot, '_admin_panel_restored', False):
                            await bot.fleet.restore_admin()
                            bot._admin_panel_restored = True
                        for guild in bot.guilds:
                            channel_id = bot.fleet.settings.panel_destination(guild.id, bot.slot, bot.primary)
                            if not channel_id:
                                continue
                            known_channel = bot.get_channel(channel_id)
                            if known_channel and getattr(known_channel, 'guild', None) and known_channel.guild.id != guild.id:
                                continue
                            previous = bot.panels.get(guild.id)
                            if previous and previous.message.channel.id == channel_id:
                                continue
                            try:
                                await bot.publish_panel(guild.id, channel_id)
                            except Exception as exc:
                                log.warning('Бот %s: стартовая панель: %s', bot.slot, str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
                    bot.control_ready = True
                    bot.startup_done = True
                    diagnostic_event('startup.discord_ready', source=f'bot-{bot.slot}',
                                     ready=True)
                    if bot.fleet:
                        bot.fleet.announce_ready()
                    elif bot.primary:
                        print('[OK] Запуск завершён. Команды основного бота: /подключить, /управление и /панель.', flush=True)
                    for index, leg in enumerate(manager.legs):
                        if leg.state == 'бан':
                            print(f'[ERROR] Браузер {index + 1}: Бан.', flush=True)
                        elif leg.error == 'Пройдите капчу' or leg.state.lower() == 'пройдите капчу':
                            print(f'- Браузер {index + 1}: Пройдите капчу.', flush=True)
                        elif leg.error:
                            print(f'[ERROR] Браузер {index + 1}: {leg.error}', flush=True)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    bot.control_ready = False
                    bot.startup_done = False
                    attempts += 1
                    delay = min(60, 5 * 2 ** min(attempts - 1, 4))
                    log.warning('Бот %s: подготовка Discord не завершена (%s). Повтор через %s сек.; браузеры сохранены.', bot.slot, type(exc).__name__, delay)
                    await asyncio.sleep(delay)
        finally:
            if bot.ready_task is current:
                bot.ready_task = None

    @bot.event
    async def on_guild_join(guild):
        await bot.sync_server(guild)

    @bot.event
    async def on_member_update(before, after):
        voice = next((vc for vc in bot.voice_clients if vc.is_connected() and vc.guild.id == after.guild.id), None)
        if voice and after.voice and after.voice.channel and after.voice.channel.id == voice.channel.id:
            await bot.refresh_speakers()

    @bot.event
    async def on_voice_state_update(member, before, after):
        if bot.user is None:
            return
        if member.id != bot.user.id:
            voice = next((vc for vc in bot.voice_clients if vc.is_connected() and vc.guild.id == member.guild.id), None)
            if voice and before.channel and before.channel.id == voice.channel.id:
                bot.authorized_speakers = frozenset(user_id for user_id in bot.authorized_speakers if user_id != member.id)
                with manager.router.lock:
                    manager.router.members.pop(member.id, None)
            if voice and after.channel and after.channel.id == voice.channel.id:
                await bot.refresh_speakers()
            if voice and ((before.channel and before.channel.id == voice.channel.id) or (after.channel and after.channel.id == voice.channel.id)):
                await bot.enforce_empty_voice_protection(voice.guild.id)
            if (voice and after.channel and after.channel.id == voice.channel.id
                    and (before.channel is None or before.channel.id != after.channel.id)):
                await bot.notify_voice_join(member, after.channel)
            return
        if before.channel is not None and after.channel is None and bot.bridge_guild_id is not None:
            if not bot.stopping:
                diagnostic_event('discord.voice_state_update', source=f'bot-{bot.slot}',
                                 before_channel_id=before.channel.id,
                                 after_channel_id=None,
                                 gateway_ready=discord_gateway_ready(bot))
                bot.voice_reconnecting = True
                bot.voice_retry_at = max(bot.voice_retry_at, time.monotonic() + 2)
                bot.authorized_speakers = frozenset()
                with manager.router.lock:
                    manager.router.members.clear()
        if after.channel is not None:
            deafened = after.self_deaf or after.deaf
            manager.set_microphone(not deafened)
            if deafened != bot.deafened:
                bot.deafened = deafened
                bot.save_state()
        for panel in bot.panels.values():
            panel.changed.set()

    if primary:
        from admin_tools import register_admin_command
        register_admin_command(bot, lambda: bot.fleet or BotFleet([(bot, '')]))
        @bot.tree.command(name='подключить', description='Выбрать бота и подключить его к голосовому каналу')
        @discord.app_commands.guild_only()
        @discord.app_commands.default_permissions(administrator=True)
        async def join(interaction):
            if not await require_control(interaction):
                return
            view = BotSelector(bot.fleet or BotFleet([(bot, '')]), interaction, join_only=True)
            await interaction.response.send_message('Выберите бота для подключения к войсу.', view=view, ephemeral=True)

        @bot.tree.command(name='управление', description='Выбрать бота и опубликовать панель управления')
        @discord.app_commands.guild_only()
        @discord.app_commands.default_permissions(administrator=True)
        async def panel_command(interaction):
            if not await require_control(interaction):
                return
            view = BotSelector(bot.fleet or BotFleet([(bot, '')]), interaction)
            await interaction.response.send_message('Выберите бота для управления.', view=view, ephemeral=True)

        @bot.tree.command(name='панель', description='Личная панель администратора: доступ, заявки и настройки ботов')
        @discord.app_commands.guild_only()
        @discord.app_commands.default_permissions(administrator=True)
        async def admin_command(interaction):
            if not await require_control(interaction):
                return
            fleet = bot.fleet or BotFleet([(bot, '')])
            from access_applications import AccessAdmin
            view = AccessAdmin(fleet.trials, interaction)
            await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

        @bot.tree.command(name='about', description='О проекте Forgotten-2 и ссылка на GitHub')
        @discord.app_commands.guild_only()
        async def about_command(interaction):
            embed = discord.Embed(title=PROJECT_NAME, description=PROJECT_DESCRIPTION, color=0xE99B35)
            embed.add_field(name='GitHub', value=f'[{PROJECT_URL}]({PROJECT_URL})', inline=False)
            embed.add_field(name='Issues / поддержка', value=f'[{PROJECT_ISSUES_URL}]({PROJECT_ISSUES_URL})', inline=False)
            embed.set_footer(text=PROJECT_FOOTER)
            view = discord.ui.View(timeout=180)
            view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label='GitHub', url=PROJECT_URL, emoji='🐙'))
            view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label='Issues', url=PROJECT_ISSUES_URL, emoji='🐞'))
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @bot.tree.error
    async def command_error(interaction, error):
        error = getattr(error, 'original', error)
        if interaction_reply_expired(error):
            log.debug('Команда Discord: ответ недоступен (код %s).', error.code)
            return
        log.warning('Slash command failed (%s, Discord code %s)', type(error).__name__, getattr(error, 'code', '—'))
        await send_interaction_error(interaction, 'Не удалось выполнить команду. Проверьте права бота.')
    return bot

def instance_lock(token):
    if IS_LINUX:
        from linux_backend import instance_lock as linux_lock
        return linux_lock(token, ROOT)
    if os.name != 'nt':
        return None
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    name = 'Local\\NektoDiscord_' + hashlib.sha256(token.encode()).hexdigest()[:24]
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise SystemExit('Не удалось проверить, запущен ли бот.')
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(handle)
        raise SystemExit('Бот уже запущен. Закройте его старое окно перед повторным запуском.')
    return kernel, handle

def prepare_matrix_audio_tools():
    import urllib.request, zipfile, io
    setup = ROOT / '.tools' / 'audio' / 'VBAudioMatrixCoconut_Setup.exe'
    setup.parent.mkdir(parents=True, exist_ok=True)
    if not setup.is_file():
        print('- Загружаем официальный установщик Matrix Coconut...', flush=True)
        data = urllib.request.urlopen('https://download.vb-audio.com/Download_Mixer/VBAudioMatrix_Setup_v2026.zip', timeout=60).read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            setup.write_bytes(archive.read('VBAudioMatrixCoconut_Setup.exe'))
    check = "$s=Get-AuthenticodeSignature -LiteralPath $env:NEKTO_AUDIO_INSTALLER; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'BUREL VINCENT'){exit 1}"
    powershell = Path(os.getenv('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    env = dict(os.environ, NEKTO_AUDIO_INSTALLER=str(setup), PSModulePath=str(powershell.parent / 'Modules'))
    subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', check], env=env, check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    return setup


def install_matrix_audio_tools():
    if IS_LINUX:
        install_audio_tools()
        return
    executable = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'VB' / 'VBAudioMatrix' / 'VBAudioMatrixCoconut_x64.exe'
    if executable.is_file():
        print('[OK] Matrix Coconut установлен. Готовность каналов проверится перед подключением звука.', flush=True)
        return
    setup = prepare_matrix_audio_tools()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        env = dict(os.environ, NEKTO_SETUP_PYTHON=sys.executable, NEKTO_SETUP_SCRIPT=str(ROOT / 'main.py'))
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
            "$p=Start-Process -FilePath $env:NEKTO_SETUP_PYTHON -ArgumentList ('\"'+$env:NEKTO_SETUP_SCRIPT+'\" --install-matrix-audio') -Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode"],
            env=env, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if not executable.is_file():
            raise RuntimeError('Matrix не установлен. Подтвердите запрос Windows на установку драйвера.')
        return
    routes = WindowsAudioRoutes(())
    before = routes.devices()
    print('- Устанавливаем дополнительные каналы Matrix. После установки требуется перезагрузка ПК.', flush=True)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    try:
        subprocess.run([str(setup), '-h', '-i'], timeout=180, startupinfo=startup)
    finally:
        for row in before:
            if row.get('Type') == 'Device':
                for role, key in enumerate(('Default', 'Default Multimedia', 'Default Communications')):
                    if row.get(key):
                        routes.run('/SetDefault', row['Item ID'], str(role))
    if not executable.is_file():
        raise RuntimeError('Установщик Matrix не добавил программу. Проверьте установку драйвера.')
    print('[OK] Matrix установлен. Перезагрузите ПК перед первым аудиоподключением.', flush=True)


def prepare_audio_tools(pairs=1):
    if IS_LINUX:
        from linux_backend import preflight
        preflight()
        return
    import urllib.request
    import zipfile
    import io
    directory = ROOT / '.tools' / 'audio'
    directory.mkdir(parents=True, exist_ok=True)
    tool = directory / 'SoundVolumeView.exe'
    if not tool.is_file():
        print('- Загружаем инструмент настройки звука Windows...', flush=True)
        data = urllib.request.urlopen('https://www.nirsoft.net/utils/soundvolumeview-x64.zip', timeout=60).read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            tool.write_bytes(archive.read('SoundVolumeView.exe'))
    if pairs > 1:
        return prepare_matrix_audio_tools()
    setup = directory / 'VoicemeeterSetup.exe'
    if not setup.is_file():
        print(f'- Загружаем Voicemeeter {"Potato" if pairs > 1 else "Banana"} с сайта разработчика...', flush=True)
        address = 'https://download.vb-audio.com/Download_CABLE/Voicemeeter8Setup_v3130.zip' if pairs > 1 else 'https://download.vb-audio.com/Download_CABLE/VoicemeeterSetup_v2130.zip'
        data = urllib.request.urlopen(address, timeout=60).read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member = next(name for name in archive.namelist() if Path(name).name.lower() == ('voicemeeter8setup.exe' if pairs > 1 else 'voicemeeterprosetup.exe'))
            setup.write_bytes(archive.read(member))
    check = "$s=Get-AuthenticodeSignature -LiteralPath $env:NEKTO_AUDIO_INSTALLER; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'BUREL VINCENT'){exit 1}"
    env = dict(os.environ, NEKTO_AUDIO_INSTALLER=str(setup))
    powershell = Path(os.getenv('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    env['PSModulePath'] = str(powershell.parent / 'Modules')
    subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', check], check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW, env=env)
    return setup


def install_audio_tools(pairs=1):
    if IS_LINUX:
        from linux_backend import preflight
        preflight()
        print('[OK] Linux: PulseAudio/PipeWire и браузер доступны. Каналы создаются отдельно для каждого бота.', flush=True)
        return
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError('Нужен Python 64-bit: аудиомост использует 64-разрядные драйверы Windows.')
    windows = sys.getwindowsversion()
    if windows.major < 10 or windows.build < 17134:
        raise RuntimeError('Нужна Windows 10 версии 1803 или новее. Проверьте версию командой winver.')
    policy = AudioPolicy()
    policy.close()
    if pairs > 1:
        if not (ROOT / '.tools' / 'audio' / 'SoundVolumeView.exe').is_file():
            prepare_audio_tools(pairs)
        return install_matrix_audio_tools()
    library = Path(os.getenv('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'VB' / 'Voicemeeter' / 'VoicemeeterRemote64.dll'
    executable = library.parent / ('voicemeeter8_x64.exe' if pairs > 1 else 'voicemeeterpro_x64.exe')
    if library.is_file() and executable.is_file() and (ROOT / '.tools' / 'audio' / 'SoundVolumeView.exe').is_file():
        print('[OK] Системный микшер установлен.', flush=True)
        return
    setup = prepare_audio_tools(pairs)
    if library.is_file() and executable.is_file():
        print('[OK] Системный микшер установлен.', flush=True)
        return
    if library.is_file() and pairs > 1:
        print('- Установлен Banana. Проверяем передачу звука по независимым каналам.', flush=True)
        return
    if not ctypes.windll.shell32.IsUserAnAdmin():
        print('- Windows запросит права администратора для установки аудиодрайвера...', flush=True)
        env = dict(os.environ, NEKTO_SETUP_PYTHON=sys.executable, NEKTO_SETUP_SCRIPT=str(ROOT / 'main.py'))
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                        "$p=Start-Process -FilePath $env:NEKTO_SETUP_PYTHON -ArgumentList ('\"'+$env:NEKTO_SETUP_SCRIPT+'\" --install-audio') -Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode"],
                       env=env, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if not library.is_file() or not executable.is_file():
            raise RuntimeError('Аудиодрайвер не установлен. Подтвердите запрос Windows на установку.')
        return
    routes = WindowsAudioRoutes(())
    before = routes.devices()
    print('- Устанавливаем аудиодрайвер. Перезагрузка может потребоваться после установки...', flush=True)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    try:
        subprocess.run([str(setup), '-h', '-i'], timeout=180, startupinfo=startup)
    finally:
        for row in before:
            if row.get('Type') != 'Device':
                continue
            for role, key in enumerate(('Default', 'Default Multimedia', 'Default Communications')):
                if row.get(key):
                    routes.run('/SetDefault', row['Item ID'], str(role))
    if not library.is_file() or not executable.is_file():
        if pairs > 1 and library.is_file():
            raise RuntimeError('Установлена Banana, но Potato не добавлен установщиком. Для нескольких ботов установите Voicemeeter Potato вместо Banana и активируйте VAIOs Extension Potato. Установщик: ' + str(setup) + '. Скрипт сайта не включён.')
        raise RuntimeError('Аудиодрайвер не установился. Проверьте запуск setup.bat от имени администратора.')
    print('[OK] Микшер установлен. Если устройства недоступны, перезагрузите ПК.', flush=True)


class ColoredConsole:
    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        color = '\x1b[32m' if text.startswith('[OK]') else '\x1b[31m' if text.startswith('[ERROR]') else '\x1b[33m' if text.startswith('[WARNING]') else ''
        return self.stream.write(color + text + ('\x1b[0m' if color else ''))

    def flush(self):
        self.stream.flush()


def configure_console():
    if IS_LINUX:
        for stream in ('stdout', 'stderr'):
            output = getattr(sys, stream)
            if output.isatty() and not isinstance(output, ColoredConsole):
                setattr(sys, stream, ColoredConsole(output))
        return
    if os.name == 'nt':
        kernel = ctypes.windll.kernel32
        kernel.GetStdHandle.argtypes = [ctypes.c_ulong]
        kernel.GetStdHandle.restype = ctypes.c_void_p
        kernel.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        # CMD text selection suspends writes and can block the Discord event loop.
        # Preserve line input/Enter and Ctrl+C, but disable QuickEdit on this console.
        input_handle = kernel.GetStdHandle(-10)
        input_mode = ctypes.c_ulong()
        if kernel.GetConsoleMode(input_handle, ctypes.byref(input_mode)):
            kernel.SetConsoleMode(input_handle, (input_mode.value | 0x80) & ~0x40)
        for stream, identifier in (('stdout', -11), ('stderr', -12)):
            output = getattr(sys, stream)
            if not output.isatty() or isinstance(output, ColoredConsole):
                continue
            handle = ctypes.windll.kernel32.GetStdHandle(identifier)
            mode = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)) and ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 4):
                setattr(sys, stream, ColoredConsole(output))


def prepare_console():
    if os.name == 'nt' and sys.stdout.isatty():
        os.system('cls')
    print('- Подготовка к запуску...', flush=True)


class BrowserProcessJob:
    def __init__(self):
        self.handle = None
        if os.name != 'nt':
            return
        from ctypes import wintypes

        class Limits(ctypes.Structure):
            _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                        ('flags', wintypes.DWORD), ('min_working', ctypes.c_size_t),
                        ('max_working', ctypes.c_size_t), ('active_limit', wintypes.DWORD),
                        ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD),
                        ('scheduling', wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [('basic', Limits), ('io', ctypes.c_uint64 * 6),
                        ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                        ('peak_process_memory', ctypes.c_size_t), ('peak_job_memory', ctypes.c_size_t)]

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            raise RuntimeError('Не удалось включить закрытие браузеров вместе с CMD.')
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
            kernel.CloseHandle(handle)
            raise RuntimeError('Windows не разрешила привязать браузеры к CMD.')
        # Keep the non-inheritable handle open for the lifetime of this Python process.
        self.handle = handle


class ConsoleShutdown:
    def __init__(self, loop, task):
        self.finished = threading.Event()
        self.callback = None
        self.signals = []
        if IS_LINUX:
            import signal
            for name in (signal.SIGTERM, signal.SIGHUP):
                previous = signal.getsignal(name)
                loop.add_signal_handler(name, task.cancel)
                self.signals.append((loop, name, previous))
            return
        if os.name != 'nt':
            return
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong)
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.SetConsoleCtrlHandler.argtypes = [handler_type, ctypes.c_int]
        self.kernel.SetConsoleCtrlHandler.restype = ctypes.c_int

        def shutdown(event):
            if event not in (1, 2, 5, 6):
                return 0
            try:
                loop.call_soon_threadsafe(task.cancel)
                self.finished.wait(4)
            except RuntimeError:
                pass
            return 1

        self.callback = handler_type(shutdown)
        if not self.kernel.SetConsoleCtrlHandler(self.callback, 1):
            raise RuntimeError('Не удалось включить обработку закрытия CMD.')

    def close(self):
        self.finished.set()
        for loop, name, previous in self.signals:
            import signal
            loop.remove_signal_handler(name)
            signal.signal(name, previous)
        self.signals.clear()
        if self.callback:
            self.kernel.SetConsoleCtrlHandler(self.callback, 0)


async def close_bot_resources(entries, fleet=None):
    clients = [client for client, _ in entries]
    if fleet and getattr(fleet, 'controller', None):
        clients.append(fleet.controller)
    for client in clients:
        client.stopping = True
    controls = {task for client in clients for task in getattr(client, 'active_controls', ())
                if task is not asyncio.current_task() and not task.done()}
    for task in controls:
        task.cancel()
    if controls:
        await asyncio.gather(*controls, return_exceptions=True)
    views = list(fleet.admin_panels.values()) if fleet else []
    for view in views:
        view.stop_updates()
    updates = [view.task for view in views if view.task and view.task is not asyncio.current_task()]
    if updates:
        await asyncio.gather(*updates, return_exceptions=True)
    try:
        results = await asyncio.gather(*(client.close() for client in clients), return_exceptions=True)
        for client, result in zip(clients, results):
            if isinstance(result, BaseException):
                log.warning('Бот %s: ошибка завершения (%s).', getattr(client, 'slot', '?'), type(result).__name__)
        if fleet and isinstance(getattr(fleet, 'settings', None), AdminSettings):
            await fleet.settings.flush()
    finally:
        if fleet and fleet.error_relay:
            await fleet.error_relay.close()


async def main():
    global session_journal
    configure_console()
    load_dotenv(ROOT / '.env')
    manual_audio = '--manual-audio' in sys.argv
    if protected_linux_browser() and (manual_audio or '--legacy-browser' in sys.argv):
        raise RuntimeError('Для запуска с сетевой изоляцией используйте Playwright через bash start.sh.')
    if manual_audio and '--legacy-browser' in sys.argv:
        raise RuntimeError('Выберите один режим браузера.')
    if manual_audio and IS_LINUX and os.geteuid() == 0:
        raise RuntimeError('Для запуска Chrome со штатной песочницей откройте рабочий стол под обычным пользователем.')
    if manual_audio and IS_LINUX and os.getenv('KAPITOSHKA_XVFB_ACTIVE') == '1':
        raise RuntimeError('Для ручного управления Chrome нужен видимый рабочий стол RDP/VNC.')
    configure_audio_priority()
    if not manual_audio and browser_proxy():
        print('[OK] Для браузеров Nekto.me и всех их вкладок настроен прокси. Discord использует прежнее подключение.', flush=True)
    token = os.getenv('DISCORD_TOKEN', '').strip()
    if not token or token == 'PASTE_DISCORD_BOT_TOKEN_HERE':
        raise SystemExit('[ERROR] Вставьте DISCORD_TOKEN в файл .env и запустите ' + ('start.sh' if IS_LINUX else 'start.bat') + ' снова.')
    lock = instance_lock(token)
    worker_locks = []
    shutdown = None
    entries = []
    fleet = None
    diagnostic_task = None
    qa_console_task = None
    diagnostic_handler = None
    diagnostic_console = None
    diagnostic_filters = []
    try:
        shutdown = ConsoleShutdown(asyncio.get_running_loop(), asyncio.current_task())
        daily_diagnostics = '--daily-diagnostics' in sys.argv
        session_journal = SessionJournal(ROOT / 'logs' / 'sessions',
            mode='daily' if daily_diagnostics else 'bridge',
            secrets=[value for key, value in os.environ.items() if key.startswith('DISCORD_TOKEN')],
            **(dict(capacity=8192,max_bytes=16_000_000,backup_count=127) if daily_diagnostics else {}))
        build_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        diagnostic_event('runtime.build', main_sha256=build_hash)
        diagnostic_handler = DiagnosticLogHandler(session_journal)
        logging.getLogger().addHandler(diagnostic_handler)
        for name in ('discord.ext.voice_recv.opus', 'discord.ext.voice_recv.reader', 'discord.voice_state', 'discord.client'):
            logger = logging.getLogger(name)
            capture = DiagnosticCaptureFilter(session_journal)
            logger.addFilter(capture)
            diagnostic_filters.append((logger, capture))
        diagnostic_task = asyncio.create_task(watch_runtime(session_journal, entries))
        print(f'[OK] Версия клиента: {build_hash[:12]}.', flush=True)
        print(f'- Диагностика сессии: {session_journal.path}', flush=True)
        (ROOT / 'recordings').mkdir(parents=True, exist_ok=True)
        configured = configured_bot_tokens(os.environ)
        if len(configured) > 4:
            raise SystemExit('[ERROR] Максимум четыре бота в системном аудиомосте.')
        legacy_browser = '--legacy-browser' in sys.argv
        if any(slot == 4 for slot, _ in configured) and (not IS_LINUX or manual_audio or legacy_browser):
            raise RuntimeError('Голосовой бот №4 с пятью браузерами требует Linux и обычный режим Playwright.')
        chrome_source = choose_chrome_source()[0] if legacy_browser else playwright_chrome_choices
        if not legacy_browser and not manual_audio and '--no-extensions' not in sys.argv:
            extension = ROOT / 'extension'
            if unpacked_extension_dirs(extension):
                chrome_source = extension_chromium_choices
            elif extension.is_dir() and any(extension.iterdir()):
                print('[WARNING] Поместите распакованное расширение с manifest.json в extension или в её подпапку.', flush=True)
        # Support non-interactive mode via env var
        private_env = os.getenv('WEB_PRIVATE_BROWSERS', '').strip().lower()
        if private_env in ('true', '1', 'yes', 'on'):
            private = True
        elif private_env in ('false', '0', 'no', 'off'):
            private = False
        else:
            if IS_LINUX:
                from linux_backend import terminal_input
                print('\n1 — Обычные окна: сохраняются настройки профиля.\n2 — Приватная сессия: режим инкогнито.', flush=True)
                while True:
                    selection = (await terminal_input('Выберите 1 или 2: ')).strip()
                    if selection in ('1', '2'):
                        private = selection == '2'
                        break
                    print('[ERROR] Выберите 1 или 2.', flush=True)
            else:
                private = choose_session_mode()
        page_audio = choose_audio_mode(chrome_source) if legacy_browser else False
        manager_class = ManualAudioBridgeManager if manual_audio else (
            (NativeFirefoxBridgeManager if chrome_source is private_firefox_copies else BridgeManager)
            if legacy_browser else PlaywrightIPCBridgeManager)
        first, second = await asyncio.to_thread(chrome_source)
        prepare_console()
        # Create a per-manager proxy manager when using the Playwright IPC bridge
        _main_proxy_manager = None
        if manager_class is PlaywrightIPCBridgeManager and create_proxy_manager_from_env is not None:
            try:
                _main_proxy_manager = create_proxy_manager_from_env(2)
            except Exception as _pm_exc:
                print(f'[WARNING] proxy_manager creation failed: {_pm_exc}', flush=True)
        _pm_kw = {'proxy_manager': _main_proxy_manager} if _main_proxy_manager is not None else {}
        manager = manager_class((first, second), open_sites=True, private=private, separate_profiles=True, browser_controls=False, **_pm_kw)
        native_mode = ('Chrome / Playwright в отдельном процессе; локальный IPC; виртуальные аудиоканалы.' if not legacy_browser else
                       'виртуальные аудиоканалы; управление Firefox через Python, исходная страница и звуки.'
                       if chrome_source is private_firefox_copies else 'системный звук; поиск и настройки вручную, страница не изменяется.')
        print('- Режим: ' + ('ручной Chrome и системный аудиомост.' if manual_audio else native_mode), flush=True)
        bot = create_bot(manager, primary=not bool(os.getenv('DISCORD_CONTROLLER_TOKEN', '').strip()))
        entries.append((bot, token))
        voice_workers = sorted(configured[1:], key=lambda item: item[0] == 4)
        for pair_number, (slot, worker_token) in enumerate(voice_workers, 1):
            count = 5 if slot == 4 else 2
            worker_lock = instance_lock(worker_token)
            if worker_lock:
                worker_locks.append(worker_lock)
            worker_choices = await asyncio.to_thread(chrome_source, pair_number, **({'count': count} if slot == 4 else {}))
            _worker_proxy_manager = None
            if manager_class is PlaywrightIPCBridgeManager and create_proxy_manager_from_env is not None:
                try:
                    _worker_proxy_manager = create_proxy_manager_from_env(count)
                except Exception as _pm_exc:
                    print(f'[WARNING] proxy_manager creation failed: {_pm_exc}', flush=True)
            _wpm_kw = {'proxy_manager': _worker_proxy_manager} if _worker_proxy_manager is not None else {}
            worker_manager = manager_class(worker_choices, open_sites=True, private=private, separate_profiles=True,
                                           browser_controls=False, browser_count=count, **_wpm_kw)
            entries.append((create_bot(worker_manager, slot=slot, primary=False), worker_token))
        fleet = BotFleet(entries)
        fleet.error_relay = ConsoleErrorRelay(fleet)
        print(f'[OK] Подготовлено браузеров: {sum(bot.manager.browser_count for bot, _ in entries)}.', flush=True)
        print(f'- Подготовлено голосовых Discord-ботов: {len(entries)}. Команды: ' + ('у отдельного основного бота.' if fleet.controller else 'у бота 1.'), flush=True)
        if len(entries) > 1 and not manager.page_audio:
            print('- Аудиоканалы каждого бота проверяются отдельно.', flush=True)
        logging.basicConfig(level=logging.WARNING, format='[%(levelname)s] %(message)s')
        if all(handler is diagnostic_handler for handler in logging.getLogger().handlers):
            diagnostic_console = logging.StreamHandler(sys.stderr)
            diagnostic_console.setFormatter(logging.Formatter('[%(levelname)s] %(message)s'))
            logging.getLogger().addHandler(diagnostic_console)
        for name, log_filter in (
            ('discord.ext.voice_recv.opus', PacketLossFilter()),
            ('discord.ext.voice_recv.reader', CryptoLogFilter()),
            ('discord.voice_state', VoiceReconnectLogFilter()),
            ('discord.client', VoiceReconnectLogFilter()),
        ):
            logger = logging.getLogger(name)
            logger.addFilter(log_filter)
            diagnostic_filters.append((logger, log_filter))
        if not manager.page_audio:
            await asyncio.to_thread(install_audio_tools, len(configured))
            fleet.configure_native_audio()
        await fleet.start_bridges()
        if os.getenv('QA_MODE','false').strip().lower() == 'true':
            from qa_console import operator_console
            qa_console_task = asyncio.create_task(operator_console(entries), name='qa-operator-console')
        print('- Запускаем Discord-бота...', flush=True)
        diagnostic_event('startup.discord_start', source='fleet', bots=len(entries))
        await fleet.run()
    except Exception as exc:
        diagnostic_error('runtime.fatal', exc)
        raise
    finally:
        if qa_console_task:
            qa_console_task.cancel()
            await asyncio.gather(qa_console_task, return_exceptions=True)
        try:
            await close_bot_resources(entries, fleet)
        finally:
            if diagnostic_task:
                diagnostic_task.cancel()
                await asyncio.gather(diagnostic_task, return_exceptions=True)
            if diagnostic_handler:
                logging.getLogger().removeHandler(diagnostic_handler)
            if diagnostic_console:
                logging.getLogger().removeHandler(diagnostic_console)
            for logger, capture in diagnostic_filters:
                logger.removeFilter(capture)
            if session_journal:
                journal, session_journal = session_journal, None
                await asyncio.to_thread(journal.close)
            for worker_lock in worker_locks:
                worker_lock[0].CloseHandle(worker_lock[1])
            if lock:
                lock[0].CloseHandle(lock[1])
            if shutdown:
                shutdown.close()
if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    try:
        if sys.argv[1:] == ['--manual-browser']:
            open_manual_chrome()
        elif '--check-site' in sys.argv:
            load_dotenv(ROOT / '.env')
            async def check_site():
                from trial_subscription import SiteBridge
                bridge = None
                try:
                    bridge = SiteBridge(SimpleNamespace(fleet=None))
                    await bridge.check_connection()
                except Exception as exc:
                    detail = str(exc) if isinstance(exc, ValueError) else bridge.failure_reason(exc) if bridge else 'Ошибка настройки веб-моста.'
                    print(f'[ERROR] Веб-панель KapiToshka ({type(exc).__name__}): {detail}', flush=True)
                    return False
                print('[OK] Веб-панель KapiToshka: HTTPS, секрет моста и API доступны. Очереди команд и голосовые сессии не запускались.', flush=True)
                return True
            if not asyncio.run(check_site()):
                raise SystemExit(1)
        elif '--check-browser-worker' in sys.argv:
            async def check_browser_worker():
                from browser_ipc import BrowserWorker
                worker = BrowserWorker()
                try:
                    result = await worker.start()
                    print(f'[OK] Playwright {result["version"]}: браузерный worker готов, IPC — {result["ipc"]}. Браузеры и сайт не запускались.', flush=True)
                finally:
                    await worker.close()
            asyncio.run(check_browser_worker())
        elif '--check-browser-launch' in sys.argv:
            load_dotenv(ROOT / '.env')
            async def check_browser_launch():
                import tempfile
                from browser_ipc import BrowserWorker
                executable = None
                if IS_LINUX:
                    from linux_backend import preflight
                    executable = preflight(audio=False)
                discord.opus.Encoder()
                worker = BrowserWorker()
                try:
                    await worker.start()
                    with tempfile.TemporaryDirectory(prefix='kapi-browser-check-') as directory:
                        try:
                            await worker.launch('startup-check', profile=directory, executable=executable, headless=False)
                            await worker.call('close', {'session': 'startup-check'})
                        finally:
                            await worker.close()
                    print('[OK] Браузер действительно запустился и закрылся. Сайт и разговоры не запускались.', flush=True)
                finally:
                    await worker.close()
            asyncio.run(check_browser_launch())
        elif '--check-linux' in sys.argv:
            if not IS_LINUX:
                raise RuntimeError('Проверку Linux нужно запускать на Ubuntu/Debian.')
            load_dotenv(ROOT / '.env')
            from linux_backend import preflight
            preflight(browser='firefox' if '--legacy-browser' in sys.argv else 'chrome')
            discord.opus.Encoder()
            print('[OK] Linux: браузер, аудиосервер, библиотеки Opus и Python готовы.', flush=True)
        elif any(flag in sys.argv for flag in ('--install-audio', '--prepare-audio', '--install-matrix-audio')):
            load_dotenv(ROOT / '.env')
            pairs = len(configured_bot_tokens(os.environ))
            if '--prepare-audio' in sys.argv:
                prepare_audio_tools(pairs)
                print('[OK] Аудиоустановщик подготовлен для переноса проекта.', flush=True)
            elif '--install-matrix-audio' in sys.argv:
                install_matrix_audio_tools()
            else:
                install_audio_tools(pairs)
        else:
            browser_job = BrowserProcessJob()
            asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        print('- Бот остановлен.')
    except Exception as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(f'[ERROR] Запуск прерван: {detail}', flush=True)
        sys.exit(1)
