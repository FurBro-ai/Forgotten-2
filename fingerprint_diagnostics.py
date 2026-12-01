import json
import logging
from pathlib import Path
import threading


_lock = threading.RLock()
FIELDS = ('webdriver', 'webgl_vendor', 'webgl_renderer', 'canvas_hash', 'hardwareConcurrency', 'deviceMemory', 'languages', 'userAgent', 'timezone')


class FingerprintLog:
    def __init__(self, directory, emit):
        directory = Path(directory)
        self.path = (directory.parent if directory.name == 'sessions' else directory) / 'fingerprint.jsonl'
        self.emit = emit
        self.previous = {}
        self.failed = False
        with _lock:
            if self.path.is_file():
                with self.path.open('rb') as stream:
                    size = stream.seek(0, 2)
                    stream.seek(max(0, size - 5_000_000))
                    if size > 5_000_000:
                        stream.readline()
                    for line in stream:
                        try:
                            record = json.loads(line)
                            if isinstance(record.get('native'), dict) and isinstance(record.get('profile'), str):
                                self.previous[record['profile']] = record
                        except (ValueError, AttributeError):
                            continue

    def write(self, record):
        if self.failed:
            return
        try:
            if not isinstance(record, dict) or not isinstance(record.get('profile'), str):
                return
            with _lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                previous = self.previous.get(record['profile'])
                native = record.get('native')
                changed = [field for field in FIELDS if isinstance(native, dict) and previous and
                           previous['native'].get(field) is not None and native.get(field) is not None and
                           previous['native'].get(field) != native.get(field)]
                with self.path.open('a', encoding='utf-8', newline='\n') as stream:
                    stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
                if isinstance(native, dict):
                    self.previous[record['profile']] = record
                if changed:
                    self.emit('fingerprint.changed', source=record.get('source'), fields=changed,
                              previous_id=previous.get('id'), fingerprint_id=record.get('id'),
                              interpretation='observed environment difference; not proof of a ban cause')
                    logging.getLogger(__name__).warning('Браузер %s: изменились диагностические поля: %s. Причина не установлена.',
                                                       record.get('source'), ', '.join(changed))
        except (OSError, ValueError, TypeError) as error:
            self.failed = True
            self.emit('fingerprint.write_error', error_type=type(error).__name__)
            logging.getLogger(__name__).warning('Журнал fingerprint недоступен (%s); работа клиента продолжается.', type(error).__name__)
