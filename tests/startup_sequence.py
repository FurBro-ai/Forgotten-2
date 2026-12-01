import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from browser_ipc import BrowserWorker, IPCPage
from session_diagnostics import SessionJournal


HTML = '''<!doctype html><html lang="ru"><meta charset="utf-8"><title>Local startup QA</title>
<h1>Локальный тест запуска и защиты</h1><p>Синтетический разговор; аудио не используется.</p>
<button id="searchCompanyBtn">Начать разговор</button>
<div id="call" class="callScreen" hidden>Local call <button id="end">Завершить разговор</button></div>
<div class="modal" role="dialog" hidden>Завершить разговор? <button id="yes" disabled>Да</button></div>
<script>
const id=location.pathname.split('/').pop();
const start=document.querySelector('#searchCompanyBtn'), call=document.querySelector('#call');
const modal=document.querySelector('.modal'), yes=document.querySelector('#yes');
const emit=action=>fetch('/action/'+id+'/'+action,{method:'POST'});
start.onclick=()=>{start.hidden=true;call.hidden=false;emit('search')};
document.querySelector('#end').onclick=()=>{modal.hidden=false;yes.disabled=true;emit('end');setTimeout(()=>{yes.disabled=false},200)};
yes.onclick=()=>{modal.hidden=true;call.hidden=true;start.hidden=false;emit('confirm')};
fetch('/observe/'+id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
webdriver:navigator.webdriver,hardwareConcurrency:navigator.hardwareConcurrency,deviceMemory:navigator.deviceMemory,
languages:[...navigator.languages],userAgent:navigator.userAgent,timezone:Intl.DateTimeFormat().resolvedOptions().timeZone})});
</script></html>'''


async def gate_boundaries():
    first = main.SiteControls()
    second = main.SiteControls()
    first.owner_bot = SimpleNamespace(control_ready=True, empty_voice_protected=lambda: False)
    second.owner_bot = SimpleNamespace(control_ready=False, empty_voice_protected=lambda: False)
    assert first._automatic_site_actions_allowed()
    assert not second._automatic_site_actions_allowed()
    second.paired_search = True
    second._button = AsyncMock(side_effect=AssertionError('A blocked paired search read site controls'))
    await second._update_paired_search()
    second._button.assert_not_awaited()
    second.owner_bot.control_ready = True
    second.owner_bot.empty_voice_protected = lambda: True
    assert not second._automatic_site_actions_allowed()
    assert first._automatic_site_actions_allowed()
    first.owner_bot.gateway_disconnected = True
    assert not first._automatic_site_actions_allowed()
    print('PASS: startup and empty-voice gates isolate each bot, block paired searches before any site read, and pause on Discord loss.')


async def run(*, headless=False, observe_only=False, output=None):
    if not observe_only:
        await gate_boundaries()
    events = []
    observations = []
    phase = ['opening-windows']
    started = time.monotonic()

    def record(kind, **fields):
        events.append(dict(time=datetime.now(timezone.utc).isoformat(), elapsed_ms=round((time.monotonic()-started)*1000),
                           phase=phase[0], kind=kind, **fields))

    async def page_handler(request):
        record('page-request', window=request.match_info['window'])
        return web.Response(text=HTML, content_type='text/html', headers={'Cache-Control': 'no-store'})

    async def action(request):
        record('site-action', window=request.match_info['window'], action=request.match_info['action'])
        return web.Response(text='ok')

    async def observe(request):
        observations.append(dict(window=request.match_info['window'], native=await request.json(),
                                 remote_address=request.remote, request_user_agent=request.headers.get('User-Agent')))
        record('page-observation', window=request.match_info['window'])
        return web.Response(text='ok')

    app = web.Application(client_max_size=16384)
    app.router.add_get('/page/{window}', page_handler)
    app.router.add_post('/action/{window}/{action:search|end|confirm}', action)
    app.router.add_post('/observe/{window}', observe)
    runner = web.AppRunner(app)
    http_loop = asyncio.SelectorEventLoop()
    thread = threading.Thread(target=http_loop.run_forever, daemon=True)
    thread.start()
    async def start_http():
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        return site._server.sockets[0].getsockname()[1]
    port = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(start_http(), http_loop))
    origin = f'http://127.0.0.1:{port}'
    result = None
    try:
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
            root = Path(directory)
            state = root / '.tools/panel-state.json'
            state.parent.mkdir()
            state.write_text(json.dumps(dict(auto_search=[True, True])), encoding='utf-8')
            choices = tuple(main.BrowserChoice(f'QA Chrome {i}', f'installed-chrome-{i}/chrome.exe') for i in (1, 2))
            manager = main.PlaywrightIPCBridgeManager(choices)
            manager.stop = AsyncMock()
            bot = main.BridgeBot(manager)
            settings = main.AdminSettings()
            settings.bot(1, 1)['empty_voice_protection'] = True
            bot.fleet = SimpleNamespace(settings=settings)
            journal = SessionJournal(root / 'logs', mode='startup-qa')
            worker = BrowserWorker(journal)
            manager.worker = worker
            channel = SimpleNamespace(members=[])
            voice = SimpleNamespace(guild=SimpleNamespace(id=1), channel=channel, is_connected=lambda: True)
            try:
                await worker.start()
                for i in (1, 2):
                    record('browser-launch-start', window=str(i))
                    await worker.launch(f'qa-{i}', profile=root / f'profile-{i}', headless=headless)
                    page = IPCPage(worker, f'qa-{i}')
                    manager.pages.append(page)
                    await page.goto(origin + '/page/' + str(i))
                    record('browser-launch-ready', window=str(i))
                manager.running = True
                assert all(leg.auto_search for leg in manager.legs)
                phase[0] = 'browsers-ready-discord-not-ready'
                for index, page in enumerate(manager.pages):
                    manager.legs[index].next_at = time.monotonic() - 1
                    await manager._update_call_state(page, index, False)
                await asyncio.sleep(.15)
                early = [event for event in events if event['kind'] == 'site-action']
                bot._connection._voice_clients[1] = voice
                bot.control_ready = True
                phase[0] = 'discord-ready-empty-voice'
                for index, page in enumerate(manager.pages):
                    manager.legs[index].next_at = time.monotonic() - 1
                    await manager._update_call_state(page, index, False)
                await bot.enforce_empty_voice_protection()
                for _ in range(3):
                    await bot.enforce_empty_voice_protection()
                await asyncio.sleep(.15)
                empty_actions = [event for event in events if event['kind'] == 'site-action' and event['phase'] == phase[0]]
                channel.members = [SimpleNamespace(bot=False)]
                phase[0] = 'human-present-explicit-search'
                assert not any(leg.auto_search for leg in manager.legs)
                for index, page in enumerate(manager.pages):
                    manager.set_auto_search(index, True)
                    manager.legs[index].next_at = time.monotonic() - 1
                    await manager._update_call_state(page, index, False)
                    await manager._update_call_state(page, index, False)
                await asyncio.sleep(.15)
                phase[0] = 'human-left-protection'
                channel.members = []
                await asyncio.gather(*(bot.enforce_empty_voice_protection() for _ in range(5)))
                for _ in range(3):
                    await bot.enforce_empty_voice_protection()
                await asyncio.sleep(.15)
                stopping = [event for event in events if event['kind'] == 'site-action' and event['phase'] == phase[0]]
                for i in ('1', '2'):
                    assert [event['action'] for event in stopping if event['window'] == i] == ['end', 'confirm']
                    per_window = [event for event in stopping if event['window'] == i]
                    assert per_window[1]['elapsed_ms'] - per_window[0]['elapsed_ms'] >= 180
                assert not any(leg.auto_search for leg in manager.legs)
                for page in manager.pages:
                    assert (await page.read_call_status())['start']
                result = dict(schema=1, origin_scope='localhost only', runtime='stock Chrome via existing BrowserWorker',
                              headless=headless, saved_auto_search=[True, True], startup_protection_enabled=True,
                              early_searches=sum(event.get('action') == 'search' for event in early),
                              empty_voice_phase_actions=len(empty_actions),
                              repeated_stop_actions=False, confirmation_wait='actual dialog/button readiness; fixture enables button after 200 ms',
                              observations=observations, events=events,
                              limitation='The local server observes requests/actions; Nekto.me ban decisions, public IP and real voice are not tested.')
                if not observe_only:
                    assert not early, 'Saved automatic search ran before Discord startup completed'
                    assert not empty_actions, 'Automatic search ran in an empty protected voice'
                if output:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                print(json.dumps({key: result[key] for key in ('early_searches', 'empty_voice_phase_actions', 'repeated_stop_actions')}, ensure_ascii=False))
                print('PASS: two local Chrome windows observed; protection ends each synthetic call once and waits for confirmation readiness.')
            finally:
                manager.running = False
                bot._connection._voice_clients.clear()
                await worker.close()
                journal.close()
                await bot.close()
    finally:
        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(runner.cleanup(), http_loop))
        finally:
            http_loop.call_soon_threadsafe(http_loop.stop)
            thread.join(timeout=5)
            if not thread.is_alive():
                http_loop.close()
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--observe-only', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    asyncio.run(run(headless=args.headless, observe_only=args.observe_only, output=args.output))
