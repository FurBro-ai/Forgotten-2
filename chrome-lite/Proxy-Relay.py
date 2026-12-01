"""Локальный HTTP-посредник для chrome-lite.

Chrome не умеет передавать логин и пароль прокси через --proxy-server, а socks5
не понимает напрямую в -Proxy у PowerShell. Этот процесс поднимает на 127.0.0.1
ретранслятор из browser_proxy.py проекта: он принимает обычный HTTP-прокси-запрос,
сам авторизуется на вашем прокси и держит туннель.

Секреты не попадают в командную строку: спецификация читается из временного файла,
который удаляется сразу после чтения. Порт печатается в stdout строкой "PORT <n>".
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from browser_proxy import ProxyConfig, ProxyRelay


def main():
    parser = argparse.ArgumentParser(description='Локальный посредник chrome-lite')
    parser.add_argument('--spec', required=True, help='Путь к JSON со спецификацией прокси')
    args = parser.parse_args()

    with open(args.spec, 'r', encoding='utf-8') as handle:
        spec = json.load(handle)
    try:
        os.remove(args.spec)
    except OSError:
        pass

    config = ProxyConfig(
        scheme=str(spec['type']),
        host=str(spec['host']),
        port=int(spec['port']),
        username=str(spec.get('username') or ''),
        password=str(spec.get('password') or ''),
    )

    relay = ProxyRelay(config)
    print(f'PORT {relay.server_address[1]}', flush=True)

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        relay.close()


if __name__ == '__main__':
    sys.exit(main())
