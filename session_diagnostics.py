import asyncio
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from logging.handlers import RotatingFileHandler
from pathlib import Path
import queue
import re
import threading
import time
from urllib.parse import urlsplit
import uuid


class JournalFileHandler(RotatingFileHandler):
    def handleError(self, record):
        import sys
        error = sys.exc_info()[1]
        if error is not None:
            raise error
        raise OSError('Diagnostic file write failed')


def safe_url(value):
    try:
        parsed = urlsplit(str(value))
        host = parsed.hostname or ''
        port = f':{parsed.port}' if parsed.port else ''
        path = re.sub(r'[^/]{25,}', '[redacted]', parsed.path)
        return f'{parsed.scheme}://{host}{port}{path}' if host else '[local]'
    except ValueError:
        return '[invalid-url]'


def event_id(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


class SessionJournal:
    def __init__(self, directory, mode='bridge', secrets=(), capacity=2048, max_bytes=5_000_000, backup_count=3):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.run_id = uuid.uuid4().hex[:12]
        self.path = directory / f'session-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{mode}-{self.run_id}.jsonl'
        self.secrets = tuple(str(value) for value in secrets if value)
        self.pending = queue.Queue(maxsize=capacity)
        self.lock = threading.RLock()
        self.states = {}
        self.counts = Counter()
        self.dropped = 0
        self.closed = False
        self.failed = ''
        self.fingerprint_log = None
        self.fingerprint_unavailable = False
        self.sequence = 0
        self.rollovers = 0
        self.sink = JournalFileHandler(self.path, maxBytes=max_bytes, backupCount=backup_count, encoding='utf-8')
        self.sink.setFormatter(logging.Formatter('%(message)s'))
        self.worker = threading.Thread(target=self._write, name='session-journal', daemon=True)
        self.worker.start()
        self.emit('session.start', mode=mode, page_payloads_recorded=False,
                  retention_segment_bytes=max_bytes, retention_segments=backup_count+1)

    def redact(self, value):
        text = str(value)
        for secret in self.secrets:
            text = text.replace(secret, '[redacted]')
        text = re.sub(r'(?:https?|wss?)://[^\s\"\'<>]+', lambda m: safe_url(m.group()), text)
        text = re.sub(r'(?i)\b(?:authorization|cookie|token|password|secret)\b\s*[:=]\s*[^\s,;]+', '[redacted]', text)
        text = re.sub(r'\b[A-Za-z\d_-]{24,}\.[A-Za-z\d_-]{6,}\.[A-Za-z\d_-]{20,}\b', '[redacted]', text)
        return text[:1024]

    def clean(self, value):
        if isinstance(value, dict):
            result = {}
            for key,item in value.items():
                key = str(key)
                if key in ('request_fields','response_fields') and isinstance(item,list):
                    allowed = re.compile(r'(?i)^(?:user-agent|accept|accept-language|accept-encoding|sec-ch-ua(?:-mobile|-platform)?|sec-fetch-(?:dest|mode|site|user)|upgrade-insecure-requests|content-type|content-length|server|cf-mitigated|cache-control|pragma|connection|upgrade|sec-websocket-version|:method|:scheme|:status)$')
                    result[key] = [dict(name=self.redact(field.get('name','')),value=self.redact(field.get('value',''))
                                        if allowed.fullmatch(str(field.get('name',''))) else safe_url(field.get('value',''))
                                        if str(field.get('name','')).lower() in ('referer','origin','location') else '[redacted]')
                                   for field in item[:128] if isinstance(field,dict)]
                elif not re.search(r'(?i)token|cookie|authorization|password|secret|payload|headers|body',key):
                    result[key] = self.clean(item)
            return result
        if isinstance(value, (list, tuple)):
            return [self.clean(v) for v in value[:32]]
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.redact(value)

    def emit(self, event, **fields):
        with self.lock:
            if self.closed or self.failed:
                return False
            self.counts[event] += 1
            self.sequence += 1
            record = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                      'monotonic': round(time.monotonic(), 6), 'run': self.run_id,
                      'sequence': self.sequence, 'event': event, **self.clean(fields)}
            try:
                self.pending.put_nowait(record)
            except queue.Full:
                self.dropped += 1
                return False
        return True

    def change(self, event, key, **fields):
        cleaned = self.clean(fields)
        with self.lock:
            if self.states.get((event, key)) == cleaned:
                return
            self.states[event, key] = cleaned
            self.emit(event, source=key, **cleaned)

    def exception(self, event, exc, **fields):
        trace = []
        tb = exc.__traceback__
        while tb:
            trace.append({'file': Path(tb.tb_frame.f_code.co_filename).name,
                          'line': tb.tb_lineno, 'function': tb.tb_frame.f_code.co_name})
            tb = tb.tb_next
        self.emit(event, error_type=type(exc).__name__, message=str(exc),
                  close_code=getattr(exc, 'code', None), trace=trace[-8:], **fields)

    def _write(self):
        try:
            while True:
                record = self.pending.get()
                try:
                    if record is None:
                        break
                    if record.get('event') == 'fingerprint.capture' and not self.fingerprint_unavailable:
                        try:
                            if self.fingerprint_log is None:
                                from fingerprint_diagnostics import FingerprintLog
                                self.fingerprint_log = FingerprintLog(self.path.parent, self.emit)
                            self.fingerprint_log.write(record.get('fingerprint'))
                        except OSError as exc:
                            self.fingerprint_unavailable = True
                            self.emit('fingerprint.write_error', error_type=type(exc).__name__)
                            logging.getLogger(__name__).warning('Журнал fingerprint недоступен (%s); работа клиента продолжается.', type(exc).__name__)
                    with self.lock:
                        dropped, self.dropped = self.dropped, 0
                    if dropped:
                        record['journal_dropped'] = dropped
                    message = json.dumps(record, ensure_ascii=False, allow_nan=False)
                    log_record = logging.LogRecord('session.diagnostics', logging.INFO, '', 0, message, (), None)
                    if self.sink.shouldRollover(log_record):
                        self.rollovers += 1
                        self.sink.doRollover()
                    if self.rollovers > self.sink.backupCount:
                        record['journal_history_lost'] = True
                        log_record.msg = json.dumps(record, ensure_ascii=False, allow_nan=False)
                    if self.sink.stream is None:
                        self.sink.stream = self.sink._open()
                    logging.StreamHandler.emit(self.sink, log_record)
                finally:
                    self.pending.task_done()
        except Exception as exc:
            self.failed = type(exc).__name__
            import sys
            sys.stderr.write(f'[WARNING] Журнал диагностики недоступен: {self.failed}.\n')
        finally:
            self.sink.close()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.emit('session.end', counts=dict(self.counts))
            self.closed = True
        deadline = time.monotonic() + 5
        while self.worker.is_alive() and time.monotonic() < deadline:
            try:
                self.pending.put(None, timeout=.1)
                break
            except queue.Full:
                continue
        self.worker.join(timeout=max(0, deadline-time.monotonic()))


class DiagnosticLogHandler(logging.Handler):
    def __init__(self, journal):
        super().__init__(logging.WARNING)
        self.journal = journal

    def emit(self, record):
        try:
            if getattr(record, '_session_journal_run', None) == self.journal.run_id:
                return
            message = record.getMessage()
            match = re.search(r'(?i)(?:closed with|close(?:_code| code)?|соединение прервано)\D{0,12}(\d{4})', message)
            error = record.exc_info[1] if record.exc_info else None
            self.journal.emit('runtime.log', logger=record.name, level=record.levelname,
                              message=message, error_type=type(error).__name__ if error else None,
                              close_code=getattr(error, 'code', None) or (int(match[1]) if match else None))
        except Exception:
            pass


class DiagnosticCaptureFilter(logging.Filter):
    def __init__(self, journal):
        super().__init__()
        self.handler = DiagnosticLogHandler(journal)

    def filter(self, record):
        if record.levelno >= logging.WARNING:
            self.handler.emit(record)
            record._session_journal_run = self.handler.journal.run_id
        return True


async def watch_runtime(journal, entries=(), interval=.5, stop=None):
    loop = asyncio.get_running_loop()
    due = loop.time() + interval
    health_at = 0
    audio_windows = {}
    while stop is None or not stop.is_set():
        await asyncio.sleep(max(0, due - loop.time()))
        now = loop.time()
        lag = now - due
        if lag >= .2:
            journal.emit('runtime.event_loop_lag', lag_ms=round(lag * 1000, 1))
        due = now + interval
        if now < health_at:
            continue
        health_at = now + 2
        for bot, _ in tuple(entries):
            manager = bot.manager
            mixer = getattr(getattr(manager.mixer, 'hub', None), 'engine', manager.mixer)
            router = getattr(manager, 'router', None)
            gaps = getattr(router, 'discord_short_gaps', 0)
            started, previous = audio_windows.get(bot.slot, (now, gaps))
            if now - started >= 10:
                if manager.audio_ready and gaps - previous >= 8:
                    logging.getLogger(__name__).warning('Бот %s: прерывистое поступление голоса из Discord: %s коротких разрывов за 10 секунд. Проверьте сеть и загрузку аудиомоста.', bot.slot, gaps - previous)
                audio_windows[bot.slot] = (now, gaps)
            else:
                audio_windows.setdefault(bot.slot, (started, previous))
            for index, leg in enumerate(manager.legs):
                journal.change('browser.state', f'bot-{bot.slot}/browser-{index+1}',
                               state=leg.state, error=leg.error, audio_error=leg.audio_error,
                               auto_search=leg.auto_search, audio_routed=manager.routed[index])
            journal.change('discord.voice_state', f'bot-{bot.slot}',
                           connected=any(voice.is_connected() for voice in bot.voice_clients))
            journal.change('audio.health', f'bot-{bot.slot}', ready=manager.audio_ready,
                           error=manager.last_error,
                           stalled=manager.audio_ready and time.monotonic() - manager.mixer.last_frame > 2)
            journal.emit('audio.metrics', source=f'bot-{bot.slot}',
                         discord_received_frames=getattr(manager, 'discord_received_frames', 0),
                         discord_rejected_frames=getattr(manager, 'discord_rejected_frames', 0),
                         discord_concealed_frames=getattr(manager, 'discord_concealed_frames', 0),
                         discord_forwarded_frames=getattr(router, 'discord_frames', 0),
                         authorized_speakers=len(getattr(bot, 'authorized_speakers', ())),
                         microphone_enabled=getattr(router, 'discord_enabled', None),
                         discord_short_gaps=gaps,
                         discord_jitter_frames=getattr(router, 'discord_jitter_frames', None),
                         notification_filter=[dict(available=value is not None,detected=value.detected if value else 0)
                                              for value in getattr(manager,'notification_filters',())],
                         rate=getattr(mixer, 'sample_rate', None),
                         ticks=getattr(mixer, 'audio_ticks', None),
                         pending_ticks=getattr(mixer, 'pending_ticks', None),
                         scheduling=getattr(mixer, 'audio_priority', None),
                         capture_frames=getattr(mixer, 'capture_frames', None),
                         capture_peak=getattr(mixer, 'capture_peak', None),
                         playback_peak=getattr(mixer, 'playback_peak', None),
                         playback_dropped=getattr(mixer, 'playback_dropped', None),
                         skipped_ticks=getattr(mixer, 'skipped_ticks', None),
                         max_lateness_ms=getattr(mixer, 'max_lateness_ms', None),
                         packet_gaps=getattr(mixer, 'packet_gaps', None),
                         last_frame_age_ms=round((time.monotonic()-manager.mixer.last_frame)*1000) if manager.audio_ready else None,
                         buffered_chunks=len(manager.mixer.received))


class PlaywrightObserver:
    def __init__(self, journal, source):
        self.journal = journal
        self.source = source
        self.requests = {}
        self.sockets = {}
        self.pages = set()

    def attach(self, page):
        if page in self.pages:
            return
        self.pages.add(page)
        page.on('request', self.request)
        page.on('requestfinished', self.finished)
        page.on('requestfailed', self.failed)
        page.on('response', self.response)
        page.on('websocket', self.websocket)
        page.on('pageerror', lambda error: self.journal.emit('browser.page_error', source=self.source,
                                                           message=str(error)))
        page.on('crash', lambda *_: self.journal.emit('browser.crash', source=self.source))
        page.on('close', lambda *_: self.closed(page))
        page.on('framenavigated', lambda frame: self.journal.emit('browser.navigation', source=self.source,
                                                                url=safe_url(frame.url)) if frame == page.main_frame else None)

    def closed(self, page):
        self.pages.discard(page)
        self.journal.emit('browser.page_closed', source=self.source)

    def request(self, request):
        if len(self.requests) >= 4096:
            oldest = next(iter(self.requests))
            self.requests.pop(oldest)
            self.journal.emit('http.tracking_capacity', source=self.source)
        self.requests[request] = time.monotonic()

    def response(self, response):
        if response.status >= 400:
            self.journal.emit('http.error_status', source=self.source, status=response.status,
                              method=response.request.method, url=safe_url(response.url))

    def finished(self, request):
        started = self.requests.pop(request, None)
        if started is not None and time.monotonic() - started >= 5:
            self.journal.emit('http.slow_request', source=self.source, method=request.method,
                              url=safe_url(request.url), duration_ms=round((time.monotonic()-started)*1000))

    def failed(self, request):
        started = self.requests.pop(request, None)
        self.journal.emit('http.request_failed', source=self.source, method=request.method,
                          url=safe_url(request.url), message=request.failure,
                          duration_ms=round((time.monotonic()-started)*1000) if started else None)

    def websocket(self, socket):
        opened = time.monotonic()
        key = event_id(f'{self.source}/{id(socket)}/{opened}')
        counts = Counter()
        self.sockets[key] = counts
        self.journal.emit('site.websocket_open', source=self.source, socket=key, url=safe_url(socket.url))
        socket.on('framesent', lambda value: counts.update({'sent_frames': 1, 'sent_bytes': len(value.encode() if isinstance(value,str) else value)}))
        socket.on('framereceived', lambda value: counts.update({'received_frames': 1, 'received_bytes': len(value.encode() if isinstance(value,str) else value)}))
        socket.on('socketerror', lambda error: self.journal.emit('site.websocket_error', source=self.source,
                                                               socket=key, message=str(error)))
        def closed(*_):
            self.sockets.pop(key, None)
            self.journal.emit('site.websocket_close', source=self.source, socket=key, close_code=None,
                              code_available=False, duration_ms=round((time.monotonic()-opened)*1000), **counts)
        socket.on('close', closed)


def summarize(paths):
    counts = Counter()
    errors = Counter()
    codes = Counter()
    sessions = {}
    invalid = 0
    for path in paths:
        with Path(path).open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                    event = record['event']
                    counts[event] += 1
                    run = record['run']
                    item = sessions.setdefault(run, {'first': record['time'], 'last': record['time'], 'events': {}})
                    item['first'] = min(item['first'], record['time'])
                    item['last'] = max(item['last'], record['time'])
                    item['events'][event] = item['events'].get(event, 0) + 1
                    if record.get('mode'):
                        item['mode'] = record['mode']
                    if record.get('error_type'):
                        errors[record['error_type']] += 1
                    if record.get('close_code') is not None:
                        codes[str(record['close_code'])] += 1
                except (ValueError, KeyError, TypeError):
                    invalid += 1
    for item in sessions.values():
        item['observed_seconds'] = round((datetime.fromisoformat(item['last'])-datetime.fromisoformat(item['first'])).total_seconds(), 3)
    return {'sessions': sessions, 'events': dict(counts), 'errors': dict(errors),
            'close_codes': dict(codes), 'invalid_lines': invalid}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('files', nargs='+')
    args = parser.parse_args()
    import glob
    files = sorted({match for value in args.files for match in glob.glob(value)})
    if not files:
        parser.error('Файлы журнала не найдены.')
    print(json.dumps(summarize(files), ensure_ascii=False, indent=2))
