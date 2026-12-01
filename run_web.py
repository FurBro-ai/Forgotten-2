#!/usr/bin/env python3
"""Start the NektoBridge web control panel.

Examples:
    python run_web.py                        # demo mode, 0.0.0.0:3000
    WEB_MODE=real python run_web.py          # real Playwright/Nekto.me engine
    WEB_HOST=127.0.0.1 WEB_PORT=3000 python run_web.py
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_env() -> None:
    """Load .env.web first, then the legacy .env without touching Discord vars."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for name in ('.env.web', '.env'):
        path = ROOT / name
        if path.is_file():
            load_dotenv(path, override=False)


def local_ip() -> str:
    """Best-effort LAN address for the startup banner (no packets are sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('10.255.255.255', 1))
            return probe.getsockname()[0]
    except OSError:
        return ''


def main() -> int:
    load_env()
    from webapp.server import Config, run

    config = Config.from_env(ROOT)
    if config.mode not in ('demo', 'real', 'auto'):
        print('WEB_MODE должен быть demo, real или auto.', file=sys.stderr)
        return 2

    print('=' * 72, flush=True)
    print('NektoBridge — веб-панель без Discord', flush=True)
    print(f'Режим: {config.mode} · собеседников: {config.browser_count}', flush=True)
    if config.host in ('0.0.0.0', '::', ''):
        print(f'Локально:   http://127.0.0.1:{config.port}', flush=True)
        address = local_ip()
        if address:
            print(f'В сети:     http://{address}:{config.port}', flush=True)
        print(f'Слушаем:    {config.host}:{config.port} (все интерфейсы)', flush=True)
    else:
        print(f'Адрес:      http://{config.host}:{config.port}', flush=True)
    print(f'Данные:     {config.data_dir}', flush=True)
    print(f'Записи:     {config.recordings_dir}', flush=True)
    if config.mode == 'demo':
        print('Демо-режим: браузеры и аудиоустройства не запускаются.', flush=True)
    if config.host not in ('127.0.0.1', '::1'):
        print('Доступ по сети открыт. Для внешнего доступа используйте HTTPS-прокси.', flush=True)
    print('=' * 72, flush=True)
    try:
        run(config)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
