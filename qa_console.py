import asyncio
import os
import sys


def read_console_command(stream):
    if os.name == 'nt':
        import msvcrt
        while msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in ('\x00', '\xe0'):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            if key in ('\r', '\n'):
                return 'enter'
            if key in ('\x03', '\x1a'):
                raise EOFError('Ввод CMD завершён.')
        return None
    import select
    if select.select([stream], [], [], 0)[0]:
        line = stream.readline()
        if not line:
            raise EOFError('Ввод терминала закрыт.')
        return 'enter' if not line.strip() else None
    return None


async def operator_console(entries, *, stream=None, read_command=None, output=print):
    stream = stream if stream is not None else sys.stdin
    if not stream.isatty():
        return
    read_command = read_command or read_console_command
    announced = {}
    while True:
        workers = {worker for bot, _ in entries
                   if (worker := getattr(bot.manager, 'worker', None)) is not None and not worker.closed}
        pending = [(worker, source, state) for worker in workers
                   for source, state in tuple(worker.qa_pending.items()) if source not in worker.sessions_closed]
        keys = {(id(worker), source) for worker, source, _ in pending}
        announced = {key: value for key, value in announced.items() if key in keys}
        for worker, source, state in pending:
            key = (id(worker), source)
            signature = state.get('status')
            if announced.get(key) != signature:
                announced[key] = signature
                frames = '; '.join(f'iframe {item.get("index")}: {item.get("url")} · aria-checked={item.get("aria_checked")}'
                                   for item in state.get('frames', [])) or 'виджет ещё загружается'
                output(f'- QA · {source}: {frames}. Ожидание до 120 с; проверка каждые 2 с.', flush=True)
                output('- Нажми Enter, когда пройдёшь капчу. Enter немедленно проверит все ожидающие окна; действий на сайте не выполняет.', flush=True)
        launching = any(getattr(getattr(bot.manager, 'launch_sequence', None), 'waiting', False) for bot, _ in entries)
        if pending and not launching:
            try:
                command = read_command(stream)
            except (EOFError, OSError, ValueError):
                return
            if command == 'enter':
                results = await asyncio.gather(*(worker.call('recheck_manual_captcha', dict(session=source), timeout=5)
                                                 for worker, source, _ in pending), return_exceptions=True)
                for (_, source, _), result in zip(pending, results):
                    if isinstance(result, Exception):
                        output(f'- QA · {source}: проверка не завершена ({type(result).__name__}); действия не повторяются.', flush=True)
                    else:
                        text = 'CAPTCHA ещё видна — ожидание продолжается.' if result.get('blocked') else 'Пауза снята. CAPTCHA больше не видна или отмечена оператором.'
                        output(f'- QA · {source}: {text}', flush=True)
        await asyncio.sleep(.1)
