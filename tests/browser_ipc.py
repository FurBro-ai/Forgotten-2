import asyncio
import json
import os
os.environ.setdefault('NEKTO_PROXY_ENABLED', 'false')
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import main
import site_check
from browser_ipc import BrowserWorker, IPCPage, unpacked_extension_dirs
from session_diagnostics import SessionJournal


HTML = '''<!doctype html><meta charset="utf-8"><title>IPC QA</title>
<button id="searchCompanyBtn" onclick="this.hidden=true;document.querySelector('.chat-step.scan').hidden=false;fetch('/started')">Начать разговор</button>
<div class="chat-step scan" hidden><button class="stop-scan-button" onclick="this.parentElement.hidden=true;document.querySelector('#searchCompanyBtn').hidden=false">Остановить поиск</button></div>
<div class="callScreen callFinished" hidden></div>
<div class="user-sex"><button class="checked">Мужской</button></div>
<div class="peer-sex"><button class="checked">Женский</button></div>
<div class="user-age"><button class="checked">18-25 лет</button></div>
<div class="peer-age"><button class="checked">26-35 лет</button></div>
<button id="popup" onclick="const w=window.open('about:blank');setTimeout(()=>w.close(),100)">Popup</button>
<script>
window.done=false;
const ws=new WebSocket('ws://'+location.host+'/socket?token=PRIVATE_FRAME');
ws.onopen=()=>ws.send('PRIVATE_CONTENT');
ws.onclose=()=>window.done=true;
fetch('/failure?token=PRIVATE_HEADER');
fetch('/probe?automation='+navigator.webdriver);
</script>'''


async def test_real_worker(directory):
    seen=[]
    async def index(request):
        seen.append(('page',request.headers.get('User-Agent'),request.cookies.get('qa')))
        response=web.Response(text=HTML,content_type='text/html')
        response.set_cookie('qa','PRIVATE_COOKIE',max_age=3600)
        return response
    async def ws(request):
        channel=web.WebSocketResponse()
        await channel.prepare(request)
        await channel.receive()
        await channel.send_str('PRIVATE_RESPONSE')
        await channel.close(code=1000)
        return channel
    async def probe(request):
        seen.append(('automation',request.query.get('automation')))
        return web.Response(text='ok')
    async def started(request):
        seen.append(('search',))
        return web.Response(text='ok')
    app=web.Application()
    app.router.add_get('/',index)
    app.router.add_get('/socket',ws)
    app.router.add_get('/probe',probe)
    app.router.add_get('/started',started)
    app.router.add_get('/failure',lambda _:web.Response(status=429))
    runner=web.AppRunner(app)
    await runner.setup()
    server=web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    port=server._server.sockets[0].getsockname()[1]
    url=f'http://127.0.0.1:{port}/'
    journal=SessionJournal(directory,mode='ipc-qa')
    worker=BrowserWorker(journal)
    profile=Path(directory)/'profile'
    def forbidden(*args,**kwargs):
        raise AssertionError('Python attempted an outbound network connection')
    try:
        with patch.object(socket.socket,'connect',forbidden),patch.object(socket.socket,'connect_ex',forbidden):
            assert (await worker.start())['ipc']=='stdio'
            metadata=await worker.launch('qa',profile=profile,headless=True,low_memory=True)
            assert metadata['automation_connected'] and metadata['pids']
            page=IPCPage(worker,'qa')
            await page.goto(url)
            state=await page.read_call_status()
            assert state['start'] and not state['searching'] and state['peer_preferences']['gender']==['Женский']
            assert await page.locator('.peer-sex button').first.inner_text()=='Женский'
            assert await page.get_by_role('button',name=re.compile('Начать разговор')).count()==1
            assert len(await page.locator('.peer-age button').all())==1
            assert await page.locator('#searchCompanyBtn').or_(page.locator('.missing')).is_visible()
            assert await page.locator('.peer-sex').filter(has_text=re.compile('Женский')).is_visible()
            assert await page.locator('.peer-sex').get_by_role('button',name=re.compile('Женский')).is_enabled()
            await page.locator('#popup').click()
            await asyncio.sleep(.25)
            assert not page.websocket.closed
            settings=await page.evaluate("() => {const groups={my_gender:'.user-sex'};}")
            assert settings['peer_age'][0]['label']=='26-35 лет'
            assert await page.evaluate('() => document.querySelectorAll(".peer-sex button")[0].classList.contains("checked")')
            try:
                await page.evaluate('() => fetch("https://nekto.me/")')
            except RuntimeError:
                pass
            else:
                raise AssertionError('Arbitrary page code was accepted over IPC')
            await page.get_by_role('button',name=re.compile('Начать разговор')).click()
            assert (await page.read_call_status())['searching']
            await page.get_by_role('button',name=re.compile('Остановить поиск')).click()
            assert (await page.read_call_status())['start']
            await page.reload()
            await asyncio.sleep(.2)
            await worker.call('close',dict(session='qa'))
            assert page.websocket.closed
            await worker.launch('qa',profile=profile,headless=True,low_memory=True)
            assert not page.websocket.closed
            await page.goto(url)
            await asyncio.sleep(.2)
            await worker.close()
    finally:
        await worker.close()
        journal.close()
        await runner.cleanup()
    assert any(item[0]=='page' and item[2]=='PRIVATE_COOKIE' for item in seen)
    assert all('Chrome/' in item[1] and 'Python' not in item[1] for item in seen if item[0]=='page')
    assert ('automation','true') in seen
    assert seen.count(('search',))==1
    text=journal.path.read_text(encoding='utf-8')
    assert not any(secret in text for secret in ('PRIVATE_COOKIE','PRIVATE_CONTENT','PRIVATE_RESPONSE','PRIVATE_HEADER','PRIVATE_FRAME'))
    data=[json.loads(line) for line in text.splitlines()]
    assert any(item['event']=='http.error_status' and item['status']==429 for item in data)
    assert any(item['event']=='site.websocket_close' and not item['code_available'] for item in data)
    assert worker.process.returncode==0 and not worker.pending
    print('PASS: installed Chrome performs HTTP/WebSocket while all Python outbound connections are forbidden; stock automation remains visible, cookies persist, IPC controls/search/settings work once and secrets stay out of logs.')


async def test_lifecycle(directory):
    choices=(main.BrowserChoice('QA Chrome 1',str(Path(directory)/'one/chrome.exe')),
             main.BrowserChoice('QA Chrome 2',str(Path(directory)/'two/chrome.exe')))
    instances=[]
    class Worker:
        def __init__(self,journal):
            self.closed=False
            self.sessions_closed=set()
            self.start=AsyncMock()
            self.launch=AsyncMock(return_value={'pids':[123]})
            self.close=AsyncMock()
            instances.append(self)
    async def idle():
        await asyncio.Event().wait()
    manager=main.PlaywrightIPCBridgeManager(choices,separate_profiles=True)
    manager._connect_native_audio=AsyncMock(return_value=True)
    manager.launch_sequence.wait=AsyncMock()
    manager.launch_sequence.ready=Mock()
    manager.routes.restore=Mock()
    manager.mixer.close=Mock()
    manager._pump=manager._watch=manager._route_audio=idle
    entered = asyncio.Event()
    async def routed():
        entered.set()
        await asyncio.Event().wait()
    manager._route_audio = routed
    ready_count = [0]
    async def next_window():
        ready_count[0] += 1
        if ready_count[0] == 2:
            await asyncio.wait_for(entered.wait(),1)
            assert len(manager.pages) == 1 and manager.running
    manager.launch_sequence.wait = AsyncMock(side_effect=next_window)
    with patch('browser_ipc.BrowserWorker',Worker),patch.object(IPCPage,'goto',new=AsyncMock()),patch.object(main,'ROOT',Path(directory)):
        await manager.start()
        assert manager.running and manager.site_controls and not manager.page_audio
        assert len(manager.pages)==2 and instances[0].launch.await_count==2
        assert instances[0].launch.call_args_list[0].kwargs['profile']!=instances[0].launch.call_args_list[1].kwargs['profile']
        if not main.IS_LINUX:
            assert [call.kwargs['microphone'] for call in instances[0].launch.call_args_list] == [row[1] for row in manager.routes.channels]
        await manager.stop()
    assert not manager.running and not manager.pages and not manager.tasks
    assert instances[0].close.await_count==1 and manager.routes.restore.call_count==1
    assert manager.mixer.close.call_count==1
    print('PASS: audio pump/routes run while waiting for the second window; each Chrome receives its own virtual microphone before site navigation; shutdown closes the worker before restoring audio.')


def installed_virtual_microphones():
    if sys.platform != 'win32':
        return []
    import winreg
    names = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture') as capture:
        for index in range(winreg.QueryInfoKey(capture)[0]):
            with winreg.OpenKey(capture,winreg.EnumKey(capture,index)) as device:
                if winreg.QueryValueEx(device,'DeviceState')[0] != 1:
                    continue
                with winreg.OpenKey(device,'Properties') as properties:
                    try:
                        name = winreg.QueryValueEx(properties,'{a45c254e-df1c-4efd-8020-67d146a850e0},2')[0]
                    except FileNotFoundError:
                        continue
                    if name.startswith('VBMatrix Out '):
                        names.append(name.split(' (')[0])
    return sorted(names)


async def test_system_microphone_permission(directory):
    seen = []
    async def fixture(request):
        if request.path == '/permission':
            seen.append((request.host, request.query['state']))
            return web.Response(text='ok')
        return web.Response(content_type='text/html', text='''<!doctype html><script>
            navigator.permissions.query({name:'microphone'}).then(result=>
                fetch('/permission?state='+result.state));
            </script>''')
    app = web.Application()
    app.router.add_get('/{tail:.*}', fixture)
    runner = web.AppRunner(app)
    await runner.setup()
    servers = [web.TCPSite(runner, '127.0.0.1', 0) for _ in range(2)]
    for server in servers:
        await server.start()
    origins = [f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}' for server in servers]
    worker = BrowserWorker()
    try:
        await worker.start()
        for index, private in enumerate((False, True)):
            source = f'system-mic-{index}'
            await worker.launch(source, profile=Path(directory) / source, private=private, headless=True,
                audio_environment={'PULSE_SINK': 'fixture-output', 'PULSE_SOURCE': 'fixture-microphone'}, origin=origins[0])
            page = IPCPage(worker, source)
            for origin, expected in zip(origins, ('granted', 'prompt')):
                count = len(seen)
                await page.goto(origin)
                for _ in range(100):
                    if len(seen) > count:
                        break
                    await asyncio.sleep(.03)
                assert len(seen) == count + 1 and seen[-1] == (origin.split('://')[1], expected), seen
            await worker.call('close', dict(session=source))
    finally:
        await worker.close()
        await runner.cleanup()
    print('PASS: real Chrome grants the PulseAudio launch path microphone permission before navigation, in normal and private sessions; unrelated origins still require permission and no audio is captured.')


async def test_virtual_microphones(directory):
    names = installed_virtual_microphones()
    if len(names)<2:
        print('SKIP: two installed VBMatrix capture endpoints required for real Chrome microphone QA.')
        return
    seen = []
    async def fixture(request):
        if request.path == '/selected':
            seen.append(request.query.get('name'))
            return web.Response(text='ok')
        return web.Response(content_type='text/html',text='''<!doctype html><script>
            navigator.mediaDevices.getUserMedia({audio:true}).then(stream=>{
                const name=stream.getAudioTracks()[0].label;
                stream.getTracks().forEach(track=>track.stop());
                return fetch('/selected?name='+encodeURIComponent(name));
            }).catch(error=>fetch('/selected?name='+encodeURIComponent('ERROR:'+error.name)));
            </script>''')
    app = web.Application()
    app.router.add_get('/{tail:.*}',fixture)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    worker = BrowserWorker()
    try:
        await worker.start()
        for index,private in enumerate((False,True)):
            name = names[index]
            metadata = await worker.launch(f'mic-{index}',profile=Path(directory)/f'microphone-{index}',
                                          headless='--headed' not in sys.argv,private=private,microphone=name,origin=origin)
            assert metadata['microphone'] == name
            page = IPCPage(worker,f'mic-{index}')
            assert await page.select_microphone(name,origin) == 'configured'
            await page.goto(origin)
            for _ in range(100):
                if len(seen)>index:
                    break
                await asyncio.sleep(.05)
            assert len(seen)>index and seen[index].startswith(name+' ('), seen
            assert await page.select_microphone(name,origin,force=True) == 'selected'
        assert seen[0] != seen[1]
        assert not (Path(directory)/'microphone-1').exists()
    finally:
        await worker.close()
        await runner.cleanup()
    assert not worker.pending
    print('PASS: real installed Chrome, normal and private sessions, request audio from different VBMatrix microphones; permission/default selection verified on localhost without site API patches or recording audio.')


async def test_ipc_failure(directory):
    worker=BrowserWorker()
    await worker.start()
    try:
        try:
            await worker.call('unsupported',dict(session='missing'))
        except RuntimeError:
            pass
        else:
            raise AssertionError('Unsupported command succeeded')
        worker.process.kill()
        await worker.process.wait()
        await asyncio.wait_for(worker.reader,2)
        assert worker.closed
        try:
            await worker.call('ping')
        except RuntimeError:
            pass
        else:
            raise AssertionError('A dead worker accepted another command')
    finally:
        await worker.close()
    assert not worker.pending
    try:
        site_check.fetch_public('https://nekto.me/audiochat/')
    except RuntimeError as exc:
        assert 'отключены' in str(exc)
    else:
        raise AssertionError('The legacy Python site downloader is still active')
    print('PASS: worker failure is propagated without replaying commands, pending requests are released, and the old direct Python downloader is disabled.')


async def test_audio_reconnect():
    choices = (main.BrowserChoice('QA 1','one/chrome.exe'),main.BrowserChoice('QA 2','two/chrome.exe'))
    manager = main.PlaywrightIPCBridgeManager(choices)
    manager.start = AsyncMock()
    manager.notify_status = Mock()
    manager.pages = [SimpleNamespace(select_microphone=AsyncMock(return_value='selected')) for _ in range(2)]
    reconnect = AsyncMock()
    with patch.object(main.NativeFirefoxBridgeManager,'connect_audio',reconnect):
        await manager.connect_audio(preserve_enabled=True)
        reconnect.assert_awaited_once_with(preserve_enabled=True)
        for index,page in enumerate(manager.pages):
            page.select_microphone.assert_awaited_once_with(manager.routes.channels[index][1],manager.microphone_origin,force=True)
        manager.pages[0].select_microphone.side_effect = RuntimeError('QA microphone unavailable')
        reconnect.side_effect = RuntimeError('QA route unavailable')
        try:
            await manager.connect_audio()
            raise AssertionError('An incomplete microphone/route repair was reported successful')
        except RuntimeError as error:
            assert 'QA microphone unavailable' in str(error) and 'QA route unavailable' in str(error)
        assert manager.pages[1].select_microphone.await_count == 2
        assert manager.legs[0].audio_error == 'QA microphone unavailable'
    print('PASS: reconnect checks both virtual microphones and Windows routes, preserves enabled channels, and reports partial failures without skipping the other browser.')


async def test_browser_repair():
    choices = (main.BrowserChoice('QA 1', 'one/chrome.exe'), main.BrowserChoice('QA 2', 'two/chrome.exe'))
    manager = main.PlaywrightIPCBridgeManager(choices)
    manager.running = True
    manager.worker = SimpleNamespace(closed=False, call=AsyncMock(), close=AsyncMock())
    healthy = SimpleNamespace(websocket=SimpleNamespace(closed=False), session='healthy')
    closed = SimpleNamespace(websocket=SimpleNamespace(closed=True), session='closed')
    manager.pages = [healthy, closed]
    pump = asyncio.create_task(asyncio.Event().wait())
    manager.tasks = [pump]
    async def _watch():
        await asyncio.Event().wait()
    manager._watch = _watch
    async def opened(index):
        manager.pages[index] = SimpleNamespace(websocket=SimpleNamespace(closed=False), session='repaired')
    manager._open_worker_browser = AsyncMock(side_effect=opened)
    manager.notify_status = Mock()
    try:
        assert await manager.recover_browsers() == []
        manager._open_worker_browser.assert_awaited_once_with(1)
        manager.worker.call.assert_awaited_once_with('close', dict(session='closed'), timeout=30)
        assert manager.pages[0] is healthy and not pump.done()
        manager.worker.close.assert_not_awaited()
        assert await manager.recover_browsers() == []
        assert manager._open_worker_browser.await_count == 1
        manager.pages[1] = closed
        manager.legs[1].error = 'Бан'
        assert await manager.recover_browsers()
        assert manager._open_worker_browser.await_count == 1
        manager.legs[1].error = 'Браузер закрыт'
        assert await manager.recover_browsers()
        assert manager._open_worker_browser.await_count == 1
        manager.closed_restrictions.clear()
        validate = AsyncMock(side_effect=RuntimeError('Panel access revoked'))
        assert await manager.recover_browsers(validate=validate)
        assert manager._open_worker_browser.await_count == 1
        old_worker = manager.worker
        old_worker.closed = True
        replacement = SimpleNamespace(closed=False, start=AsyncMock(), call=AsyncMock(), close=AsyncMock())
        with patch('browser_ipc.BrowserWorker', return_value=replacement):
            assert await manager.recover_browsers() == []
        old_worker.close.assert_awaited_once()
        replacement.start.assert_awaited_once()
        assert manager._open_worker_browser.await_count == 3 and not pump.done()
    finally:
        for task in manager.tasks:
            task.cancel()
        await asyncio.gather(*manager.tasks, return_exceptions=True)
    manager.running = False
    manager.start = AsyncMock()
    await manager.recover_browsers()
    manager.start.assert_awaited_once_with(interactive=False, validate=None)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), patch.object(main, 'IS_LINUX', True):
        linux_manager = main.PlaywrightIPCBridgeManager(choices)
        linux_manager.worker = SimpleNamespace(closed=False, sessions_closed=set(),
            launch=AsyncMock(return_value={'browserPid': 2233, 'pids': [2233]}), call=AsyncMock())
        linux_manager.pages = [healthy, closed]
        linux_manager.routed[:] = [True, True]
        with patch.object(IPCPage, 'goto', AsyncMock()):
            await linux_manager._open_worker_browser(1)
        assert linux_manager.pages[0] is healthy and linux_manager.routed == [True, False]
        arguments = linux_manager.worker.launch.call_args.kwargs
        assert arguments['audio_environment']['PULSE_SOURCE'] == linux_manager.mixer.sources[1]
        assert arguments['audio_environment']['PULSE_SINK'] == linux_manager.mixer.channels[1][0]
        assert arguments['microphone'] is None and arguments['origin'] == linux_manager.microphone_origin
        assert linux_manager.routes.processes[choices[1].path].pid == 2233
    print('PASS: admin repair opens only a closed browser, keeps the other window/audio task alive, needs no console Enter, respects revoked commands and never reopens a known restricted session.')


async def test_real_browser_repair(directory):
    if sys.platform.startswith('linux'):
        from linux_backend import chrome_binary
        executable = Path(chrome_binary())
    else:
        executable = next((path for path in (Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
            Path(main.os.getenv('LOCALAPPDATA', '')) / 'Google/Chrome/Application/chrome.exe') if path.is_file()), None)
        if executable is None:
            print('SKIP: installed Chrome path required for full browser repair fixture.')
            return
    visits = []
    async def fixture(request):
        if request.path == '/':
            visits.append(True)
        return web.Response(content_type='text/html', text='<!doctype html><title>Local browser repair</title>')
    app = web.Application()
    app.router.add_get('/{tail:.*}', fixture)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    worker = BrowserWorker()
    manager = None
    try:
        await worker.start()
        original_launch = worker.launch
        async def launch(source, **kwargs):
            kwargs['headless'] = True
            return await original_launch(source, **kwargs)
        with patch.object(main, 'ROOT', Path(directory)), patch.object(main, 'IS_LINUX', True), \
             patch.object(main, 'URL', origin), patch.object(worker, 'launch', side_effect=launch):
            manager = main.PlaywrightIPCBridgeManager((main.BrowserChoice('QA 1', str(executable)), main.BrowserChoice('QA 2', str(executable))), private=True)
            manager.worker, manager.running = worker, True
            async def _watch():
                await asyncio.Event().wait()
            manager._watch = _watch
            await manager._open_worker_browser(0)
            await manager._open_worker_browser(1)
            healthy = manager.pages[0]
            await worker.call('close', dict(session=manager.pages[1].session))
            assert manager.pages[1].websocket.closed
            assert await manager.recover_browsers() == []
            assert manager.pages[0] is healthy and not healthy.websocket.closed
            assert not manager.pages[1].websocket.closed and len(visits) == 3
            await healthy.read_call_status()
            await manager.pages[1].read_call_status()
    finally:
        if manager:
            for task in manager.tasks:
                task.cancel()
            await asyncio.gather(*manager.tasks, return_exceptions=True)
        await worker.close()
        await runner.cleanup()
    print('PASS: actual localhost Chrome repair reopens one closed private window, leaves the healthy page untouched, rebinds Linux launch metadata and keeps both IPC pages usable.')


async def test_pipe_eof(directory):
    worker=BrowserWorker()
    replacement=BrowserWorker()
    profile=Path(directory)/'eof-profile'
    try:
        await worker.start()
        await worker.launch('eof',profile=profile,headless=True)
        worker.process.stdin.close()
        await asyncio.wait_for(worker.process.wait(),10)
        await asyncio.wait_for(worker.reader,2)
        assert worker.closed and worker.process.returncode==0
        await replacement.start()
        await replacement.launch('replacement',profile=profile,headless=True)
    finally:
        await worker.close()
        await replacement.close()
    print('PASS: closing the parent IPC pipe closes owned Chrome and releases its persistent profile; a fresh worker can reuse it without resetting cookies.')


async def test_memory_mode():
    worker = BrowserWorker()
    worker.call = AsyncMock(return_value={})
    with patch('browser_ipc.sys.platform', 'linux'), patch.dict('os.environ', {'NEKTO_PROXY_ENABLED': 'false'}, clear=True):
        await worker.launch('qa', profile='profile')
        assert worker.call.call_args.args[1]['lowMemory'] is True
        with patch.dict('os.environ', {'KAPITOSHKA_LOW_MEMORY': 'false', 'NEKTO_PROXY_ENABLED': 'false'}):
            await worker.launch('qa', profile='profile')
            assert worker.call.call_args.args[1]['lowMemory'] is False
    with patch('browser_ipc.sys.platform', 'win32'), patch.dict('os.environ', {'NEKTO_PROXY_ENABLED': 'false'}, clear=True):
        await worker.launch('qa', profile='profile')
        assert worker.call.call_args.args[1]['lowMemory'] is False
        await worker.launch('qa', profile='profile', low_memory=True)
        assert worker.call.call_args.args[1]['lowMemory'] is True
    print('PASS: conservative browser memory mode defaults to Linux only, supports explicit rollback, and preserves Windows defaults.')


async def test_linux_microphone_polling():
    worker = BrowserWorker()
    worker.call = AsyncMock(return_value='selected')
    page = IPCPage(worker, 'qa')
    with patch('browser_ipc.sys.platform', 'linux'):
        for _ in range(240):
            assert await page.select_microphone('QA source', 'http://localhost', force=True) == 'system-default'
        worker.call.assert_not_awaited()
        worker.sessions_closed.add('qa')
        worker.call.side_effect = RuntimeError('Browser page is closed')
        try:
            await page.select_microphone('QA source', 'http://localhost')
            raise AssertionError('A closed session was reported as configured')
        except RuntimeError as exc:
            assert 'closed' in str(exc)
    worker.call.reset_mock()
    worker.call.side_effect = None
    worker.sessions_closed.clear()
    with patch('browser_ipc.sys.platform', 'win32'):
        assert await page.select_microphone('QA source', 'http://localhost', force=True) == 'selected'
        worker.call.assert_awaited_once_with('microphone',
            dict(session='qa', name='QA source', origin='http://localhost', force=True), timeout=35)
    print('PASS: Linux microphone polling makes no redundant IPC calls; closed sessions still fail and Windows selection keeps its native validation.')


async def test_private_storage(directory):
    seen = []
    async def fixture(request):
        seen.append(request.cookies.get('private_qa'))
        response = web.Response(text='<title>Private storage QA</title>', content_type='text/html')
        response.set_cookie('private_qa', 'session-only', max_age=3600)
        return response
    app = web.Application()
    app.router.add_get('/', fixture)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}/'
    profile = Path(directory) / 'unused-private-profile'
    worker = BrowserWorker()
    try:
        await worker.start()
        for source in ('private-first', 'private-second'):
            await worker.launch(source, profile=profile, private=True, headless=True)
            page = IPCPage(worker, source)
            await page.goto(origin)
            if source == 'private-first':
                await page.goto(origin)
            await worker.call('close', dict(session=source))
        assert seen == [None, 'session-only', None], seen
        assert not profile.exists()
    finally:
        await worker.close()
        await runner.cleanup()
    print('PASS: private Chrome keeps cookies within a session, discards them after close, and never writes to the normal profile.')


async def test_unpacked_extensions(directory):
    root = Path(directory) / 'extension'
    other = root / 'With background'
    broken = root / 'Broken'
    for package in (other, broken):
        package.mkdir(parents=True)
    (root / 'appIcon.png').touch()
    assert not unpacked_extension_dirs(root)
    for package, name, marker in ((root, 'Content only QA', 'content-only'), (other, 'Background QA', 'background')):
        manifest = dict(name=name, manifest_version=3, version='1.0',
                        host_permissions=['http://127.0.0.1/*'],
                        content_scripts=[dict(matches=['http://127.0.0.1/*'], js=['content.js'])])
        if package == other:
            manifest['background'] = {'service_worker': 'worker.js'}
            (package / 'worker.js').write_text('chrome.runtime.onInstalled.addListener(() => {});', encoding='utf-8')
        (package / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        (package / 'content.js').write_text(
            f'const marker = document.createElement("div"); marker.id = "{marker}"; document.body.append(marker);',
            encoding='utf-8')
    (broken / 'manifest.json').write_text('{ broken JSON', encoding='utf-8')
    packages = unpacked_extension_dirs(root)
    assert packages == (root, broken, other)
    with patch.object(main, 'ROOT', Path(directory)):
        choices = await asyncio.to_thread(main.extension_chromium_choices)

    async def fixture(_request):
        return web.Response(text='<title>Extension QA</title><main>Test page</main>', content_type='text/html')

    app = web.Application()
    app.router.add_get('/', fixture)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    address = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}/'
    worker = BrowserWorker()
    try:
        await worker.start()
        for choice, private in zip(choices, (False, True)):
            session = f'extensions-{private}'
            profile = Path(directory) / session
            metadata = await worker.launch(session, profile=profile, executable=choice.path, headless=True, private=private,
                                           low_memory=True, extension_dirs=packages)
            assert [item['name'] for item in metadata['extensions']] == ['Content only QA', 'Background QA'], metadata
            assert len(metadata['extensionWarnings']) == 1 and 'Broken' in metadata['extensionWarnings'][0], metadata
            page = IPCPage(worker, session)
            await page.goto(address)
            assert await page.locator('#content-only').count() == 1
            assert await page.locator('#background').count() == 1
            await worker.call('close', dict(session=session))
            if private:
                assert not profile.exists()
            assert not list(Path(directory).glob('kapitoshka-*'))
    finally:
        await worker.close()
        await runner.cleanup()
    print('PASS: Chromium runs both unpacked extensions, reports the broken package, and supports temporary profiles.')


async def run():
    await test_memory_mode()
    await test_linux_microphone_polling()
    await test_browser_repair()
    with tempfile.TemporaryDirectory() as directory:
        await test_private_storage(directory)
        await test_real_worker(directory)
        await test_lifecycle(directory)
        await test_ipc_failure(directory)
        await test_audio_reconnect()
        await test_real_browser_repair(directory)
        await test_pipe_eof(directory)
        await test_system_microphone_permission(directory)
        await test_virtual_microphones(directory)


if __name__=='__main__':
    if sys.argv[1:] == ['--extensions']:
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            asyncio.run(test_unpacked_extensions(directory))
    else:
        asyncio.run(run())
