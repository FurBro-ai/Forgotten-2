"""Small atomic JSON store used by the web application.

Every file lives inside ``data/web`` and is written with ``os.replace`` so a
crash can never leave a half-written JSON document behind.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable


class JsonStore:
    def __init__(self, path: Path, default: Any):
        self.path = Path(path)
        self.default = default
        self._data: Any = None
        self.lock = asyncio.Lock()

    def load_sync(self) -> Any:
        if self._data is not None:
            return self._data
        try:
            raw = self.path.read_text(encoding='utf-8')
            data = json.loads(raw)
        except (OSError, ValueError):
            data = json.loads(json.dumps(self.default))
        if not isinstance(data, type(self.default)):
            data = json.loads(json.dumps(self.default))
        self._data = data
        return self._data

    async def load(self) -> Any:
        async with self.lock:
            return self.load_sync()

    def _write_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, ensure_ascii=False, indent=2) + '\n'
        fd, temporary = tempfile.mkstemp(prefix=self.path.name + '.', dir=str(self.path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    async def save(self) -> None:
        async with self.lock:
            self._write_sync()

    async def read(self) -> Any:
        async with self.lock:
            return self.load_sync()

    async def update(self, mutate: Callable[[Any], Any]) -> Any:
        """Mutate the document under a lock, then persist it atomically."""
        async with self.lock:
            data = self.load_sync()
            result = mutate(data)
            self._write_sync()
            return result
