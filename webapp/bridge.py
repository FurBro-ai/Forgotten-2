"""Bridge adapters: a real Nekto.me/Playwright engine and a safe demo engine.

The web application never talks to Discord. ``RealBridge`` reuses the existing
browser automation and audio router from ``main.py`` but drives it directly
from the web API instead of a Discord voice client.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

log = logging.getLogger(__name__)

PEER_NAMES = [
    'Собеседник 1', 'Собеседник 2', 'Собеседник 3',
    'Собеседник 4', 'Собеседник 5', 'Собеседник 6',
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class EventLog:
    """In-memory log with optional JSONL persistence and live subscribers."""

    def __init__(self, path=None, maxlen: int = 600):
        self.path = path
        self.entries: deque[dict] = deque(maxlen=maxlen)
        self.listeners: set[Callable[[dict], None]] = set()
        self.lock = threading.Lock()
        self.counter = 0

    def add(self, level: str, message: str, **fields: Any) -> dict:
        with self.lock:
            self.counter += 1
            entry = {
                'id': self.counter,
                'ts': time.time(),
                'time': now_iso(),
                'level': level,
                'message': message,
                **fields,
            }
            self.entries.append(entry)
            if self.path is not None:
                try:
                    import json
                    with open(self.path, 'a', encoding='utf-8') as handle:
                        handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
                except OSError:
                    pass
            listeners = list(self.listeners)
        for listener in listeners:
            try:
                listener(entry)
            except Exception:
                pass
        return entry

    def info(self, message: str, **fields: Any) -> dict:
        return self.add('info', message, **fields)

    def warning(self, message: str, **fields: Any) -> dict:
        return self.add('warning', message, **fields)

    def error(self, message: str, **fields: Any) -> dict:
        return self.add('error', message, **fields)

    def recent(self, limit: int = 150) -> list[dict]:
        with self.lock:
            return list(self.entries)[-limit:]

    def subscribe(self, callback: Callable[[dict], None]) -> None:
        self.listeners.add(callback)

    def unsubscribe(self, callback: Callable[[dict], None]) -> None:
        self.listeners.discard(callback)


@dataclass
class BridgeConfig:
    mode: str = 'demo'
    browser_count: int = 2
    private: bool = True
    open_sites: bool = True
    start_timeout: float = 600.0


def demo_settings_groups() -> dict:
    def rows(labels, selected):
        return [{'label': label, 'selected': label in selected, 'disabled': False} for label in labels]

    return {
        'my_gender': rows(['Парень', 'Девушка', 'Некто'], ['Парень']),
        'peer_gender': rows(['Парень', 'Девушка'], ['Девушка']),
        'my_age': rows(['18-21', '22-25', '26-35', '36+'], ['22-25']),
        'peer_age': rows(['18-21', '22-25', '26-35', '36+'], ['18-21']),
    }


class BridgeBase:
    mode = 'demo'
    monitor_stereo = True

    def __init__(self, config: BridgeConfig, events: EventLog):
        self.config = config
        self.events = events
        self.browser_count = max(1, min(int(config.browser_count), 5))
        self.running = False
        self.starting = False
        self.stopping = False
        self.monitor = True
        self.microphone = True
        self.started_at: float | None = None
        self.last_error = ''
        self.legs: list[dict] = []
        for index in range(self.browser_count):
            self.legs.append({
                'index': index,
                'enabled': True,
                'state': 'Отключён',
                'peer': None,
                'started_at': None,
                'search_started_at': None,
                'error': '',
                'audio_error': '',
                'audio': False,
                'settings': {
                    'my_gender': ['Парень'],
                    'peer_gender': ['Девушка'],
                    'my_age': ['22-25'],
                    'peer_age': ['18-21'],
                },
            })
        self.on_change: Callable[[], None] | None = None

    def changed(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass

    def set_on_change(self, callback: Callable[[], None] | None) -> None:
        self.on_change = callback

    def state(self) -> dict:
        return {
            'mode': self.mode,
            'running': self.running,
            'starting': self.starting,
            'stopping': self.stopping,
            'started_at': self.started_at,
            'monitor': self.monitor,
            'microphone': self.microphone,
            'last_error': self.last_error,
            'browser_count': self.browser_count,
            'legs': self.legs,
        }

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    async def restart(self) -> None:
        await self.stop()
        await self.start()

    async def set_leg_enabled(self, index: int, enabled: bool) -> None:
        leg = self.leg(index)
        leg['enabled'] = bool(enabled)
        leg['state'] = 'В разговоре' if enabled and self.running else ('Отключён' if not enabled else 'Ожидание звонка')
        leg['audio'] = bool(enabled and self.running)
        self.changed()

    async def find_partner(self, index: int) -> None:
        raise NotImplementedError

    async def next_partner(self, index: int) -> None:
        raise NotImplementedError

    async def disconnect_partner(self, index: int) -> None:
        raise NotImplementedError

    async def prepare_settings(self, index: int) -> dict:
        return demo_settings_groups()

    async def apply_settings(self, index: int, values: dict) -> None:
        leg = self.leg(index)
        for key in ('my_gender', 'peer_gender', 'my_age', 'peer_age'):
            if key in values and isinstance(values[key], list):
                leg['settings'][key] = [str(item)[:40] for item in values[key]][:8]
        self.changed()

    def leg(self, index: int) -> dict:
        if not 0 <= int(index) < len(self.legs):
            raise ValueError('Нет такого собеседника.')
        return self.legs[int(index)]

    def read_monitor(self) -> bytes | None:
        if not self.running:
            return None
        return b'\x00' * 1920

    def feed_mic(self, user_id: int, pcm: bytes) -> None:
        return None

    def set_monitor(self, enabled: bool) -> None:
        self.monitor = bool(enabled)
        self.events.info('Мониторинг ' + ('включён' if enabled else 'выключен'))
        self.changed()

    def set_microphone(self, enabled: bool) -> None:
        self.microphone = bool(enabled)
        self.events.info('Микрофон ' + ('включён' if enabled else 'выключен'))
        self.changed()

    async def close(self) -> None:
        try:
            await self.stop()
        except Exception:
            pass


class DemoBridge(BridgeBase):
    """Deterministic engine used when no browser/audio runtime is configured."""

    mode = 'demo'
    monitor_stereo = False

    def __init__(self, config: BridgeConfig, events: EventLog):
        super().__init__(config, events)
        self._timers: dict[int, asyncio.Task] = {}
        self._peer_counter = 0

    async def start(self) -> None:
        if self.running:
            return
        self.starting = True
        self.changed()
        await asyncio.sleep(0.4)
        self.running = True
        self.starting = False
        self.started_at = time.time()
        for leg in self.legs:
            if leg['enabled']:
                leg['state'] = 'В разговоре'
                leg['peer'] = self._next_peer()
                leg['started_at'] = time.time()
                leg['audio'] = True
                leg['error'] = ''
                leg['audio_error'] = ''
        self.events.info('Демо-мост запущен', legs=len(self.legs))
        self.changed()

    async def stop(self) -> None:
        if not self.running and not self.starting:
            return
        self.stopping = True
        self.changed()
        for task in self._timers.values():
            task.cancel()
        self._timers.clear()
        await asyncio.sleep(0.2)
        self.running = False
        self.starting = False
        self.stopping = False
        self.started_at = None
        for leg in self.legs:
            leg['state'] = 'Отключён'
            leg['peer'] = None
            leg['audio'] = False
            leg['started_at'] = None
        self.events.info('Демо-мост остановлен')
        self.changed()

    def _next_peer(self) -> str:
        self._peer_counter += 1
        return PEER_NAMES[(self._peer_counter - 1) % len(PEER_NAMES)] + f' #{self._peer_counter}'

    async def _complete_search(self, index: int, delay: float = 1.6) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        leg = self.leg(index)
        if not self.running or not leg['enabled']:
            return
        leg['state'] = 'В разговоре'
        leg['peer'] = self._next_peer()
        leg['started_at'] = time.time()
        leg['search_started_at'] = None
        leg['audio'] = True
        self.events.info(f'Собеседник {index + 1}: найден {leg["peer"]}', leg=index + 1)
        self.changed()

    def _schedule(self, index: int, delay: float) -> None:
        previous = self._timers.pop(index, None)
        if previous:
            previous.cancel()
        self._timers[index] = asyncio.create_task(self._complete_search(index, delay))

    async def find_partner(self, index: int) -> None:
        leg = self.leg(index)
        if not self.running:
            raise ValueError('Сначала запустите мост.')
        if not leg['enabled']:
            raise ValueError('Собеседник отключён.')
        leg['state'] = 'Поиск собеседника'
        leg['peer'] = None
        leg['started_at'] = None
        leg['search_started_at'] = time.time()
        leg['audio'] = False
        self.events.info(f'Собеседник {index + 1}: поиск запущен', leg=index + 1)
        self._schedule(index, 1.4)
        self.changed()

    async def next_partner(self, index: int) -> None:
        await self.find_partner(index)

    async def disconnect_partner(self, index: int) -> None:
        leg = self.leg(index)
        leg['state'] = 'Ожидание звонка'
        leg['peer'] = None
        leg['started_at'] = None
        leg['audio'] = False
        self.events.info(f'Собеседник {index + 1}: разговор завершён', leg=index + 1)
        self.changed()


class RealBridge(BridgeBase):
    """Adapter around ``main.PlaywrightIPCBridgeManager``."""

    mode = 'real'

    def __init__(self, config: BridgeConfig, events: EventLog):
        super().__init__(config, events)
        import main as engine  # noqa: WPS433 - intentional lazy import
        from proxy_manager import create_proxy_manager_from_env

        self.engine = engine
        engine.session_journal = None
        self._start_task: asyncio.Task | None = None
        
        # Create proxy manager
        self.proxy_manager = create_proxy_manager_from_env(self.browser_count)
        
        choices = engine.playwright_chrome_choices(count=self.browser_count)
        self.manager = engine.PlaywrightIPCBridgeManager(
            choices,
            open_sites=config.open_sites,
            private=config.private,
            separate_profiles=True,
            browser_controls=False,
            browser_count=self.browser_count,
            proxy_manager=self.proxy_manager,
        )
        self.manager.session_label = 'Web'
        self.manager.fleet = None
        self.manager.owner_bot = None
        self._sync_legs()
        self.events.info('Движок браузера готов', mode='real', browsers=self.browser_count)

    def _sync_legs(self) -> None:
        for index, source in enumerate(self.manager.legs[:len(self.legs)]):
            leg = self.legs[index]
            leg['enabled'] = bool(getattr(source, 'enabled', True))
            leg['state'] = getattr(source, 'state', leg['state']) or leg['state']
            leg['started_at'] = getattr(source, 'started_at', None)
            leg['search_started_at'] = getattr(source, 'search_started_at', None)
            leg['error'] = getattr(source, 'error', '') or ''
            leg['audio_error'] = getattr(source, 'audio_error', '') or ''
            leg['audio'] = bool(index < len(self.manager.routed) and self.manager.routed[index])
            groups = getattr(source, 'settings_groups', None)
            if groups:
                leg['settings'] = {
                    key: [row['label'] for row in rows if row.get('selected')]
                    for key, rows in groups.items()
                    if isinstance(rows, list)
                }

    def state(self) -> dict:
        self._sync_legs()
        self.running = bool(self.manager.running)
        self.starting = bool(self._start_task and not self._start_task.done())
        self.monitor = bool(getattr(self.manager, 'monitor', True))
        self.microphone = bool(getattr(self.manager, 'microphone', True))
        self.last_error = getattr(self.manager, 'last_error', '') or self.last_error
        if self.running and self.started_at is None:
            self.started_at = time.time()
        if not self.running:
            self.started_at = None
        return super().state()

    async def start(self) -> None:
        if self.running or (self._start_task and not self._start_task.done()):
            return
        self.starting = True
        self.last_error = ''
        self.events.info('Запуск браузеров и аудиомоста…')
        self.changed()

        async def runner() -> None:
            try:
                await asyncio.wait_for(self.manager.start(interactive=False), timeout=self.config.start_timeout)
                self.running = True
                self.started_at = time.time()
                self.events.info('Мост запущен', browsers=self.browser_count)
            except asyncio.TimeoutError:
                self.last_error = 'Запуск не завершился за отведённое время.'
                self.events.error(self.last_error)
            except Exception as exc:
                self.last_error = str(exc) or type(exc).__name__
                self.events.error('Не удалось запустить мост: ' + self.last_error)
            finally:
                self.starting = False
                self.changed()

        self._start_task = asyncio.create_task(runner(), name='web-bridge-start')

    async def stop(self) -> None:
        if self._start_task and not self._start_task.done():
            self._start_task.cancel()
            await asyncio.gather(self._start_task, return_exceptions=True)
        self._start_task = None
        self.stopping = True
        self.changed()
        try:
            await self.manager.stop()
            self.events.info('Мост остановлен')
        except Exception as exc:
            self.last_error = str(exc) or type(exc).__name__
            self.events.error('Остановка: ' + self.last_error)
        finally:
            self.running = False
            self.stopping = False
            self.started_at = None
            self.changed()

    async def set_leg_enabled(self, index: int, enabled: bool) -> None:
        await self.manager.set_leg_enabled(int(index), bool(enabled))
        await super().set_leg_enabled(index, enabled)
        self.events.info(f'Собеседник {int(index) + 1}: ' + ('включён' if enabled else 'отключён'))

    async def find_partner(self, index: int) -> None:
        await self.manager.find_partner(int(index))
        self.events.info(f'Собеседник {int(index) + 1}: поиск запущен')
        self.changed()

    async def next_partner(self, index: int) -> None:
        await self.manager.next_partner(int(index))
        self.events.info(f'Собеседник {int(index) + 1}: следующий')
        self.changed()

    async def disconnect_partner(self, index: int) -> None:
        await self.manager.disconnect_partner(int(index))
        self.events.info(f'Собеседник {int(index) + 1}: разговор завершён')
        self.changed()

    async def prepare_settings(self, index: int) -> dict:
        return await self.manager.prepare_settings(int(index))

    async def apply_settings(self, index: int, values: dict) -> None:
        await self.manager.apply_settings(int(index), values)
        await super().apply_settings(index, values)
        self.events.info(f'Собеседник {int(index) + 1}: фильтры обновлены')

    def set_monitor(self, enabled: bool) -> None:
        self.manager.set_monitor(bool(enabled))
        super().set_monitor(enabled)

    def set_microphone(self, enabled: bool) -> None:
        self.manager.set_microphone(bool(enabled))
        super().set_microphone(enabled)

    def read_monitor(self) -> bytes | None:
        if not self.manager.running or not getattr(self.manager, 'audio_ready', False):
            return None
        return self.manager.router.read_monitor()

    def feed_mic(self, user_id: int, pcm: bytes) -> None:
        if not self.manager.running:
            return
        self.manager.feed_discord(int(user_id), pcm)

    def get_proxy_stats(self) -> dict:
        """Get proxy statistics for all browsers."""
        if hasattr(self, 'proxy_manager') and self.proxy_manager:
            return self.proxy_manager.get_all_stats()
        return {}

    async def rotate_proxy(self, browser_index: int) -> dict:
        """Force rotate proxy for a specific browser."""
        if hasattr(self, 'proxy_manager') and self.proxy_manager:
            await self.proxy_manager.force_rotate_proxy(browser_index)
            return {'success': True, 'browser_index': browser_index}
        return {'success': False, 'error': 'Proxy manager not available'}

    async def close(self) -> None:
        if self._start_task:
            self._start_task.cancel()
            await asyncio.gather(self._start_task, return_exceptions=True)
        await self.manager.stop()
        
        # Close proxy manager
        if hasattr(self, 'proxy_manager') and self.proxy_manager:
            await self.proxy_manager.close()


async def create_bridge(config: BridgeConfig, events: EventLog) -> BridgeBase:
    mode = (config.mode or 'demo').strip().lower()
    if mode in ('real', 'auto'):
        try:
            return RealBridge(config, events)
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
            if mode == 'real':
                events.error('Реальный движок недоступен: ' + detail + '. Запущен демо-режим.')
            else:
                events.warning('Реальный движок недоступен: ' + detail + '. Запущен демо-режим.')
    return DemoBridge(config, events)
