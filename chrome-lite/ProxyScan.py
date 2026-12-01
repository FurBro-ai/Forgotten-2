"""Сбор и проверка бесплатных HTTP-прокси для chrome-lite.

Скачивает публичные списки, проверяет каждый прокси реальным HTTPS-запросом
(то есть через CONNECT, как это делает Chrome), замеряет задержку и для самых
быстрых запрашивает у ip-api тип адреса: датацентр, прокси или мобильный.

Вывод — JSON в файл, чтобы PowerShell не зависел от кодировки консоли.
"""

import argparse
import asyncio
import json
import re
import sys

import aiohttp

SOURCES = [
    'https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt',
    'https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt',
    'https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt',
    'https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt',
]

PROBE_URL = 'https://icanhazip.com'
CLASSIFY_URL = ('http://ip-api.com/json/?fields=status,query,country,city,isp,'
                'org,as,hosting,proxy,mobile')
ADDRESS = re.compile(r'^(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})$')


def parse_list(text):
    found = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        line = re.sub(r'^[a-zA-Z]+://', '', line).rstrip('/')
        match = ADDRESS.match(line)
        if match:
            found.append((match.group(1), int(match.group(2))))
    return found


async def download(session, url):
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as response:
            if response.status != 200:
                return []
            return parse_list(await response.text())
    except Exception:
        return []


async def probe(session, host, port, timeout, semaphore):
    """Проверяет прокси запросом по HTTPS — так проверяется поддержка CONNECT."""
    url = f'http://{host}:{port}'
    loop = asyncio.get_running_loop()
    started = loop.time()
    async with semaphore:
        try:
            async with session.get(PROBE_URL, proxy=url,
                                   timeout=aiohttp.ClientTimeout(total=timeout)) as response:
                if response.status != 200:
                    return None
                text = (await response.text()).strip()
            elapsed = int((loop.time() - started) * 1000)
            if not re.fullmatch(r'[0-9a-fA-F:.]+', text):
                return None
            return {'host': host, 'port': port, 'exitIp': text, 'latencyMs': elapsed}
        except Exception:
            return None


async def classify(session, item, timeout):
    url = f'http://{item["host"]}:{item["port"]}'
    try:
        async with session.get(CLASSIFY_URL, proxy=url,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            data = await response.json(content_type=None)
        if data.get('status') != 'success':
            return item
        item.update({
            'country': data.get('country') or '',
            'city': data.get('city') or '',
            'isp': data.get('isp') or '',
            'asn': data.get('as') or '',
            'hosting': bool(data.get('hosting')),
            'proxyFlag': bool(data.get('proxy')),
            'mobile': bool(data.get('mobile')),
        })
    except Exception:
        pass
    return item


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True, help='куда записать JSON')
    parser.add_argument('--max-check', type=int, default=800, help='сколько адресов проверять')
    parser.add_argument('--keep', type=int, default=25, help='сколько лучших оставить')
    parser.add_argument('--timeout', type=float, default=8.0)
    parser.add_argument('--concurrency', type=int, default=250)
    parser.add_argument('--source', action='append', default=[])
    args = parser.parse_args()

    sources = SOURCES + args.source
    # Проверяем сертификаты так же строго, как Chrome: иначе «живыми» окажутся прокси с подменой TLS.
    connector = aiohttp.TCPConnector(limit=args.concurrency)
    async with aiohttp.ClientSession(connector=connector) as session:
        lists = await asyncio.gather(*[download(session, url) for url in sources])

        unique = []
        seen = set()
        for group in lists:
            for host, port in group:
                if (host, port) in seen:
                    continue
                seen.add((host, port))
                unique.append((host, port))
        total = len(unique)
        sample = unique[:args.max_check]

        print(f'lists: {len(sources)}, addresses: {total}, checking: {len(sample)}', flush=True)

        semaphore = asyncio.Semaphore(args.concurrency)
        results = await asyncio.gather(*[
            probe(session, host, port, args.timeout, semaphore) for host, port in sample
        ])
        alive = [item for item in results if item]
        alive.sort(key=lambda item: item['latencyMs'])
        print(f'alive: {len(alive)}', flush=True)

        best = alive[:args.keep]
        best = await asyncio.gather(*[classify(session, item, args.timeout) for item in best])

    payload = {
        'checked': len(sample),
        'total': total,
        'alive': len(alive),
        'proxies': best,
    }
    with open(args.out, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    print(f'best: {len(best)} -> {args.out}', flush=True)
    return 0


def quiet_loop():
    """Прокси-пустышки рвут соединения; это нормальный ход сканирования, а не ошибка."""
    loop = asyncio.new_event_loop()
    def handler(_loop, context):
        error = context.get('exception')
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        _loop.default_exception_handler(context)
    loop.set_exception_handler(handler)
    asyncio.set_event_loop(loop)
    return loop


if __name__ == '__main__':
    loop = quiet_loop()
    try:
        sys.exit(loop.run_until_complete(main()))
    except KeyboardInterrupt:
        sys.exit(130)
    finally:
        loop.close()
