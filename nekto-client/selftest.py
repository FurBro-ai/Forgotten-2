"""Самопроверка клиента без поиска собеседника.

Берёт у сервера свежий анонимный токен тем же способом, что и страница чата,
затем поднимает ChatClient с этим токеном и тем же User-Agent и проверяет,
что авторизация проходит. Поиск не запускается: живые люди не затрагиваются.
"""

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import socketio

import client as nekto

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36')


async def issue_token() -> str:
    sio = socketio.AsyncClient(reconnection=False)
    token_holder = {}

    @sio.on('notice')
    async def notice(data):
        raw = data
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                print(f'notice(text): {raw[:200]}')
                return
        if not isinstance(raw, dict):
            return
        node = raw.get('notice') if isinstance(raw.get('notice'), dict) else raw
        inner = node.get('data') if isinstance(node.get('data'), dict) else node
        info = inner.get('tokenInfo') or {}
        if info.get('authToken'):
            token_holder['token'] = info['authToken']

    await sio.connect('https://im.nekto.me', headers={'User-Agent': UA},
                      socketio_path='socket.io', transports=['websocket'], wait_timeout=20)
    await sio.emit('action', {'action': 'auth.getToken', 'deviceType': 2, 'version': 14,
                              't': int(time.time() * 1000), 'timeZone': 'Europe/Moscow',
                              'locale': 'ru', 'isTouch': False, 'safari': False})
    for _ in range(40):
        if token_holder.get('token'):
            break
        await asyncio.sleep(0.25)
    await sio.disconnect()
    if not token_holder.get('token'):
        raise RuntimeError('сервер не выдал токен')
    return token_holder['token']


async def main():
    token = await issue_token()
    print(f'получен анонимный токен: {token[:12]}…')

    config = nekto.Config(
        token=token,
        user_agent=UA,
        log_dir=Path(__file__).resolve().parent / 'logs',
    )
    script = nekto.setup_logging(config.log_dir)
    print('лог:', script)

    chat = nekto.ChatClient(config)
    try:
        await chat._connect_once()
        await chat.wait_authenticated()
        print('RESULT: авторизация пройдена')
        return 0
    except Exception as error:
        print(f'RESULT: FAIL — {type(error).__name__}: {error}')
        return 1
    finally:
        await chat.shutdown()


raise SystemExit(asyncio.run(main()))
