import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from browser_ipc import BrowserWorker, IPCPage, WorkerCommandError, runtime_paths
from session_diagnostics import SessionJournal


async def unit():
    node, _ = runtime_paths()
    script = r'''
const assert=require('node:assert/strict');
const {BrowserTransport,retryRead}=require('./browser_transport.cjs');
(async()=>{
const {navigatePage}=require('./browser_transport.cjs');
const navigationEvents=[];
const navigationDelays=[];
let navigationCount=0;
const fakePage={isClosed:()=>false,goto:async(url,options)=>{
  assert.equal(url,'https://local.invalid/page');
  assert.equal(options.waitUntil,'domcontentloaded');
  assert(options.timeout>0&&options.timeout<=180000);
  if(++navigationCount<3)throw Error('net::ERR_SOCKS_CONNECTION_FAILED');
  return {status:()=>200};
}};
const allowed=async()=>true;
const delay=async ms=>navigationDelays.push(ms);
assert.equal((await navigatePage(fakePage,'https://local.invalid/page','qa',
  (...args)=>navigationEvents.push(args),allowed,delay)).status(),200);
assert.equal(navigationCount,3);
assert.deepEqual(navigationDelays,[1000,2000]);
assert.equal(navigationEvents.length,2);
for(const denied of [false,true]){
 navigationCount=0;
 fakePage.goto=async()=>{navigationCount++;throw Error('net::ERR_SOCKS_CONNECTION_FAILED');};
 await assert.rejects(navigatePage(fakePage,'https://local.invalid/page','qa',()=>{},async()=>!denied,async()=>{}),
   {name:denied?'Error':'ProxyUnavailable',message:denied?'net::ERR_SOCKS_CONNECTION_FAILED':'Прокси недоступен'});
 assert.equal(navigationCount,denied?1:3);
}
for(const reason of ['TimeoutError','net::ERR_CERT_AUTHORITY_INVALID','net::ERR_NAME_NOT_RESOLVED']){
 navigationCount=0;
 fakePage.goto=async()=>{navigationCount++;throw Error(reason);};
 await assert.rejects(navigatePage(fakePage,'https://local.invalid/page','qa',()=>{},allowed,async()=>{}));
 assert.equal(navigationCount,1);
}
navigationCount=0;
fakePage.goto=async()=>{navigationCount++;throw Error('net::ERR_PROXY_CONNECTION_FAILED');};
await assert.rejects(navigatePage(fakePage,'https://local.invalid/page','qa',()=>{},allowed,async()=>{}),
  {name:'ProxyUnavailable',message:'Прокси недоступен'});
assert.equal(navigationCount,3);
fakePage.isClosed=()=>true;
navigationCount=0;
fakePage.goto=async()=>{navigationCount++;throw Error('net::ERR_PROXY_CONNECTION_FAILED');};
await assert.rejects(navigatePage(fakePage,'https://local.invalid/page','qa',()=>{},allowed,async()=>{}));
assert.equal(navigationCount,1);
console.log('PASS: navigation retries temporary SOCKS errors at most twice, preserves one deadline, stops for restrictions, closed pages and other failures.');

const events=[];
const watch=new BrowserTransport({url:()=> 'https://local.invalid/page'},'qa',(event,source,data)=>events.push({event,...data}));
let clock=0;watch.now=()=>clock;
watch.onSocketOpen({requestId:'a',url:'wss://local.invalid/socket?token=PRIVATE_KEY'});
for(let i=0;i<40;i++)watch.onSocketFrame({requestId:'a',response:{opcode:1,payloadData:'PRIVATE_CONVERSATION'}},'received');
watch.onSocketClose({requestId:'a'});
assert.equal(watch.state().close_code,null);assert.equal(watch.state().reconnect_due,false);
clock=10000;assert.equal(watch.state().reconnect_due,true);
assert.equal(events.at(-1).last_events.length,20);
assert(!JSON.stringify(events).includes('PRIVATE'));
watch.onResponse({type:'Fetch',response:{status:429,url:'https://local.invalid/rate'}});
assert.equal(watch.state().restricted,'HTTP 429');assert.equal(watch.state().reconnect_due,false);
watch.mainFrame='main';
watch.onResponse({type:'Document',frameId:'child',response:{status:200,url:'https://local.invalid/child'}});
assert.equal(watch.state().restricted,'HTTP 429');
watch.onRequest({type:'Document',frameId:'child',request:{url:'https://local.invalid/captcha-widget',method:'GET'},redirectResponse:{url:'https://local.invalid/frame',status:302}});
assert.equal(watch.state().restricted,'HTTP 429');
assert.equal(watch.state().interaction_blocked,false);
assert.equal(events.at(-1).main_frame,false);
watch.onResponse({type:'Document',frameId:'child',response:{status:403,url:'https://local.invalid/captcha-widget'}});
assert.equal(watch.state().restricted,'HTTP 429');
watch.onRequest({type:'Document',frameId:'main',request:{url:'https://local.invalid/challenge?token=PRIVATE',method:'GET'},redirectResponse:{url:'https://local.invalid/entry',status:302}});
assert.equal(watch.state().restricted,'CAPTCHA redirect');
watch.onResponse({type:'Document',frameId:'main',response:{status:200,url:'https://local.invalid/page'}});
watch.onSocketOpen({requestId:'b',url:'wss://local.invalid/socket'});
const bytes=Buffer.alloc(2);bytes.writeUInt16BE(1008);
watch.onSocketFrame({requestId:'b',response:{opcode:8,payloadData:bytes.toString('base64')}},'received');
watch.onSocketClose({requestId:'b'});
assert.equal(watch.state().close_code,1008);assert(watch.state().restricted);
assert(!JSON.stringify(events).includes('PRIVATE'));
let attempts=0;const delays=[];
const emit=()=>{};
await retryRead('snapshot',{},async()=>{if(++attempts<4){const e=Error('navigation');e.name='TimeoutError';throw e;}return true},emit,async delay=>delays.push(delay));
assert.equal(attempts,4);assert.deepEqual(delays,[1000,2000,4000]);
attempts=0;
await assert.rejects(retryRead('locator',{operation:'click'},async()=>{attempts++;const e=Error('ack lost');e.name='TimeoutError';throw e},emit,async()=>{}));
assert.equal(attempts,1);
attempts=0;
await assert.rejects(retryRead('read',{},async()=>{attempts++;throw Error('Unsupported DOM read')},emit,async()=>{}));
assert.equal(attempts,1);
attempts=0;delays.length=0;
await assert.rejects(retryRead('snapshot',{},async()=>{attempts++;const e=Error('read timeout');e.name='TimeoutError';throw e},emit,async delay=>delays.push(delay)));
assert.equal(attempts,4);assert.deepEqual(delays,[1000,2000,4000]);
assert.equal(await retryRead('snapshot',{},async()=>42,emit),42);
console.log('PASS: bounded private metadata, unknown/available close codes, HTTP/challenge guards and 1/2/4s safe-read retries; clicks never replay.');
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    process = await asyncio.create_subprocess_exec(str(node), '-', stdin=asyncio.subprocess.PIPE,
                                                  stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    output, error = await process.communicate(script.encode())
    assert process.returncode == 0, error.decode()
    print(output.decode().strip())


async def backoff():
    controls = main.SiteControls()
    page = SimpleNamespace(session='qa', recover_connection=AsyncMock(return_value='reloaded'))
    controls.pages = [page]
    controls.legs = [main.Leg(auto_search=True)]
    controls.action_locks = [asyncio.Lock()]
    controls._attention = AsyncMock(return_value='')
    controls.worker = SimpleNamespace(event=Mock())
    transport = dict(outage_id=1)
    clock = [100.0]
    with patch.object(main.time, 'monotonic', side_effect=lambda: clock[0]):
        await controls._automatic_reconnect(0, transport)
        assert page.recover_connection.await_count == 0
        for due in (104, 108, 116):
            clock[0] = due
            await controls._automatic_reconnect(0, transport)
        assert page.recover_connection.await_count == 3
        assert controls.legs[0].auto_search
        clock[0] = 131
        await controls._automatic_reconnect(0, transport)
        assert controls.legs[0].auto_search
        clock[0] = 132
        await controls._automatic_reconnect(0, transport)
        assert not controls.legs[0].auto_search
        assert page.recover_connection.await_count == 3
        await controls._automatic_reconnect(0, transport)
        assert controls._reconnect_backoff[0]['exhausted']
        assert page.recover_connection.await_count == 3
    controls.legs[0].auto_search = True
    controls._reconnect_backoff.clear()
    controls.legs[0].next_at = 1
    controls._attention.return_value = 'Бан'
    await controls._automatic_reconnect(0, transport)
    assert page.recover_connection.await_count == 3
    assert not controls.action_locks[0].locked()
    controls.set_auto_search(0, True)
    assert 0 not in controls._reconnect_backoff
    controls.legs[0].auto_search = False
    controls.legs[0].next_at = 1
    controls._attention.return_value = ''
    await controls._automatic_reconnect(0, transport)
    assert page.recover_connection.await_count == 4
    assert not controls.legs[0].auto_search
    print('PASS: reconnect uses backoff, permits confirmation after attempt 3, stops after 3 attempts and never acts on a ban.')


async def queue_retry():
    worker = BrowserWorker()
    worker._call_once = AsyncMock(side_effect=[WorkerCommandError('busy', 'QueueBusy'), WorkerCommandError('busy', 'QueueBusy'), 'ok'])
    with patch('browser_ipc.asyncio.sleep', new=AsyncMock()) as sleep:
        assert await worker.call('locator', dict(operation='click'), timeout=12) == 'ok'
        assert [item.args[0] for item in sleep.await_args_list] == [1, 2]
    worker._call_once = AsyncMock(side_effect=WorkerCommandError('uncertain', 'ActionUnconfirmed'))
    try:
        await worker.call('locator', dict(operation='click'))
    except WorkerCommandError:
        pass
    else:
        raise AssertionError('Uncertain action was replayed')
    assert worker._call_once.await_count == 1
    print('PASS: only a queue rejection before dispatch can retry a mutation; lost acknowledgements never replay it.')


async def fixture(directory):
    visits = []
    mutations = []
    channels = []
    close_socket = [True]

    async def index(request):
        if request.path not in ('/', '/forbidden', '/limited', '/captcha', '/plain-captcha', '/late-challenge',
                                '/restriction-evidence', '/restriction-popup'):
            return web.Response(status=404)
        visits.append(request.path)
        if request.path == '/forbidden':
            return web.Response(text='<button>Начать разговор</button>', content_type='text/html', status=403)
        if request.path == '/captcha':
            return web.Response(text='<div id="mask_cap" hidden></div><div id="mask_cap">manual check</div>', content_type='text/html')
        if request.path == '/plain-captcha':
            return web.Response(text='<meta charset="utf-8"><p>Пройдите капчу.</p>', content_type='text/html')
        if request.path == '/late-challenge':
            return web.Response(text='''<button id="arm" onclick="setTimeout(() => {
document.querySelector('h1').hidden = false;
}, 150)">Prepare fixture</button>
<button id="covered" style="position:absolute;top:80px;left:0" onclick="fetch('/mutate')">Начать разговор</button>
<div style="position:absolute;top:80px;left:0;width:300px;height:40px"></div>
<h1 hidden>Подтвердите, что вы не робот</h1>''', content_type='text/html')
        html = '''<button id="searchCompanyBtn" onclick="fetch('/mutate')">Начать разговор</button>
<div class="callScreen" id="active" hidden><span id="call-label">Local active call fixture</span>
<span hidden>Возможно, у собеседника возникли проблемы с интернетом</span></div>
<button id="waiting" onclick="document.querySelector('#call-label').textContent='Ожидание собеседника'">Waiting fixture</button>
<button id="exchanging" onclick="document.querySelector('#call-label').textContent='Обмен данными с собеседником...'">Exchange fixture</button>
<button id="connection-error" onclick="document.querySelector('#call-label').textContent='Возможно, у собеседника возникли проблемы с интернетом'">Connection error fixture</button>
<button id="call-ready" onclick="document.querySelector('#call-label').textContent='Разговор с Некто'">Ready fixture</button>
<button id="activate" onclick="document.querySelector('#active').hidden=false;document.querySelector('#searchCompanyBtn').hidden=true">Activate local fixture</button>
<button id="deactivate" onclick="document.querySelector('#active').hidden=true;document.querySelector('#searchCompanyBtn').hidden=false">Deactivate local fixture</button>
<script>const ws=new WebSocket('ws://'+location.host+'/ws?token=PRIVATE_QUERY');</script>'''
        if request.path == '/restriction-evidence':
            html += '<h1>ОГРАНИЧЕНИЕ</h1><div class="banPopup" hidden>БАН</div>'
        if request.path == '/restriction-popup':
            html += '<div class="banPopup">Доступ временно ограничен</div>'
        if request.path == '/limited':
            html += '<script>fetch("/rate")</script>'
        return web.Response(text=html, content_type='text/html')

    async def ws(request):
        channel = web.WebSocketResponse()
        channels.append(channel)
        await channel.prepare(request)
        await channel.send_str('PRIVATE_CONVERSATION')
        if close_socket[0]:
            await channel.close(code=1011, message=b'PRIVATE_REASON')
        else:
            async for _ in channel:
                pass
        return channel

    async def mutate(request):
        mutations.append(True)
        return web.Response(text='ok')

    app = web.Application()
    app.router.add_get('/ws', ws)
    app.router.add_get('/mutate', mutate)
    app.router.add_get('/rate', lambda _: web.Response(status=429))
    app.router.add_get('/{name:.*}', index)
    runner = web.AppRunner(app)
    http_loop = asyncio.SelectorEventLoop()
    http_thread = threading.Thread(target=http_loop.run_forever, daemon=True)
    http_thread.start()
    async def start_http():
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        return site
    site = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(start_http(), http_loop))
    origin = f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'
    journal = SessionJournal(directory, mode='reliability-qa')
    worker = BrowserWorker(journal)
    try:
        await worker.start()
        await worker.launch('qa', profile=Path(directory) / 'profile', headless=True)
        page = IPCPage(worker, 'qa')
        await page.goto(origin + '/')
        for _ in range(100):
            state = await page.read_call_status()
            if state['transport']['outage_id']:
                break
            await asyncio.sleep(.05)
        assert state['transport']['reason'] == 'websocket-closed'
        args = dict(session='qa', spec=dict(kind='css', selector='#searchCompanyBtn'), operation='click')
        reordered = dict(reversed(list(args.items())))
        reordered['spec'] = dict(reversed(list(args['spec'].items())))
        await asyncio.gather(worker.call('locator', args), worker.call('locator', reordered))
        await asyncio.sleep(.1)
        assert len(mutations) == 1, mutations
        await asyncio.sleep(10.1)
        state = await page.read_call_status()
        assert state['transport']['reconnect_due']
        await page.locator('#activate').click()
        assert (await page.read_call_status())['connection_phase'] == ''
        controls = main.SiteControls()
        controls.legs = [main.Leg(auto_search=False)]
        controls.action_locks = [asyncio.Lock()]
        controls.session_label = ''
        controls.set_call_audio = Mock()
        for selector, expected in (
                ('waiting', 'Ожидание собеседника'),
                ('exchanging', 'Обмен данными с собеседником'),
                ('connection-error', 'Соединение с собеседником не установлено'),
                ('call-ready', 'В разговоре')):
            await page.locator('#' + selector).click()
            observed = await page.read_call_status()
            assert observed['connected'] is True
            assert observed['connection_phase'] == ('' if expected == 'В разговоре' else expected)
            await controls._update_call_state(page, 0, False)
            assert controls.legs[0].state == expected, controls.legs[0].state
            controls.set_call_audio.assert_called_with(0, True)
            assert (controls.legs[0].started_at is not None) == (expected == 'В разговоре')
            assert (controls.legs[0].started_unix is not None) == (expected == 'В разговоре')
        print('PASS: waiting, data exchange and connection failure keep their own labels; hidden errors do not affect call state or audio routing.')
        assert await page.recover_connection(state['transport']['outage_id']) == 'busy'
        assert len(visits) == 1
        await page.locator('#deactivate').click()
        await page.goto(origin + '/#/searching')
        assert (await page.read_call_status())['searchRoute']
        assert await page.recover_connection(state['transport']['outage_id']) == 'busy'
        assert len(visits) == 1
        await page.goto(origin + '/#/peer')
        close_socket[0] = False
        assert await page.recover_connection(state['transport']['outage_id']) == 'reloaded'
        for _ in range(100):
            if (await page.read_call_status())['transport']['outage_id'] is None:
                break
            await asyncio.sleep(.05)
        assert (await page.read_call_status())['transport']['ready']
        assert len(visits) == 2
        await page.goto(origin + '/forbidden')
        assert (await page.read_call_status())['attention'] == 'HTTP 403'
        try:
            await page.reload()
        except WorkerCommandError:
            pass
        else:
            raise AssertionError('403 was retried')
        await page.goto(origin + '/limited')
        for _ in range(100):
            if (await page.read_call_status())['transport']['restricted'] == 'HTTP 429':
                break
            await asyncio.sleep(.05)
        assert (await page.read_call_status())['transport']['restricted'] == 'HTTP 429'
        await page.goto(origin + '/late-challenge')
        await page.locator('#arm').click()
        try:
            await page.locator('#covered').click(timeout=1000)
        except WorkerCommandError as exc:
            assert str(exc) == 'Пройдите капчу', str(exc)
        else:
            raise AssertionError('Covered click was treated as confirmed')
        assert len(mutations) == 1, mutations
        await page.goto(origin + '/captcha')
        assert (await page.read_call_status())['attention'] == 'Пройдите капчу'
        try:
            await page.reload()
        except WorkerCommandError:
            pass
        else:
            raise AssertionError('CAPTCHA was refreshed')
        await page.goto(origin + '/plain-captcha#/')
        for route in ('/', '/peer', '/searching'):
            await page.goto(origin + '/plain-captcha#' + route)
            state = await page.read_call_status()
            assert state['attention'] == 'Пройдите капчу'
            assert state['searchRoute'] == (route == '/searching')
            try:
                await page.recover_connection(1)
            except WorkerCommandError as exc:
                assert str(exc) == 'Пройдите капчу'
            else:
                raise AssertionError('An active manual check was not protected on ' + route)
        assert visits.count('/plain-captcha') == 1
        await page.goto(origin + '/restriction-evidence')
        state = await page.read_call_status()
        assert (state['attention'], state['restriction_evidence']) == ('Бан', 'page-text')
        await page.goto(origin + '/restriction-popup')
        state = await page.read_call_status()
        assert (state['attention'], state['restriction_evidence']) == ('Бан', 'visible-popup')
        await page.goto(origin + '/')
        state = await page.read_call_status()
        assert not state['attention'] and state['restriction_evidence'] is None
    finally:
        async def close_channels():
            for channel in channels:
                if not channel.closed:
                    await channel.close()
        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(close_channels(), http_loop))
            await worker.close()
            journal.close()
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(runner.cleanup(), http_loop))
        finally:
            http_loop.call_soon_threadsafe(http_loop.stop)
            http_thread.join(timeout=5)
            if not http_thread.is_alive():
                http_loop.close()
    records = [json.loads(line) for line in journal.path.read_text(encoding='utf-8').splitlines()]
    assert any(row['event'] == 'ipc.duplicate_suppressed' and row['scope'] == 'identical-inflight-command' for row in records)
    incidents = [row for row in records if row['event'] == 'session.incident']
    assert any(row['reason'] == 'websocket-closed' for row in incidents)
    assert any(row['http_403_observed'] for row in incidents)
    assert any(row['http_429_observed'] for row in incidents)
    assert {'page-text', 'visible-popup'} <= {row.get('restriction_evidence') for row in incidents}
    assert all(len(row['last_events']) <= 20 for row in incidents)
    assert 'PRIVATE' not in json.dumps(records)
    print('PASS: localhost Chrome reconnects once after a real WebSocket failure, suppresses a concurrent duplicate click, blocks 403/429/CAPTCHA retries and saves only private-safe event metadata.')


async def media_smoke(*, standard_protected=False):
    html = '''<!doctype html><meta charset="utf-8"><button id="run">Start media test</button><pre id="result">pending</pre>
<script>
document.querySelector('#run').onclick = async () => {
  const first = new RTCPeerConnection({iceServers: []});
  const second = new RTCPeerConnection({iceServers: []});
  const audio = new AudioContext();
  const oscillator = audio.createOscillator();
  const output = audio.createMediaStreamDestination();
  const result = {connected: false, outboundPackets: 0, inboundPackets: 0, inboundBytes: 0,
    firstCandidates: 0, secondCandidates: 0};
  const sleep = delay => new Promise(resolve => setTimeout(resolve, delay));
  const gather = async peer => {
    const deadline = performance.now() + 4000;
    while (peer.iceGatheringState !== 'complete' && performance.now() < deadline) await sleep(25);
  };
  try {
    oscillator.connect(output);
    oscillator.start();
    await audio.resume();
    for (const track of output.stream.getAudioTracks()) first.addTrack(track, output.stream);
    await first.setLocalDescription(await first.createOffer());
    await gather(first);
    await second.setRemoteDescription(first.localDescription);
    await second.setLocalDescription(await second.createAnswer());
    await gather(second);
    await first.setRemoteDescription(second.localDescription);
    const deadline = performance.now() + 8000;
    while (second.connectionState !== 'connected' && performance.now() < deadline) await sleep(50);
    await sleep(500);
    result.connected = second.connectionState === 'connected';
    result.firstState = first.connectionState;
    result.secondState = second.connectionState;
    result.ice = [];
    for (const [peer, name] of [[first, 'firstCandidates'], [second, 'secondCandidates']]) {
      const ice = {peer: name, gathering: peer.iceGatheringState, connection: peer.iceConnectionState,
        signaling: peer.signalingState, remoteCandidates: 0, pairs: []};
      for (const report of (await peer.getStats()).values()) {
        if (report.type === 'local-candidate') result[name]++;
        if (report.type === 'remote-candidate') ice.remoteCandidates++;
        if (report.type === 'candidate-pair') ice.pairs.push({state: report.state,
          nominated: !!report.nominated, requestsSent: report.requestsSent || 0,
          responsesReceived: report.responsesReceived || 0});
        if (report.type === 'outbound-rtp') result.outboundPackets += report.packetsSent || 0;
        if (report.type === 'inbound-rtp') {
          result.inboundPackets += report.packetsReceived || 0;
          result.inboundBytes += report.bytesReceived || 0;
        }
      }
      result.ice.push(ice);
    }
  } catch (error) { result.error = error.name; }
  finally {
    first.close(); second.close(); oscillator.stop();
    output.stream.getTracks().forEach(track => track.stop());
    await audio.close();
    document.querySelector('#result').textContent = JSON.stringify(result);
  }
};
</script>'''
    async def index(_request):
        return web.Response(text=html, content_type='text/html')
    app = web.Application()
    app.router.add_get('/', index)
    runner = web.AppRunner(app)
    worker = BrowserWorker()
    try:
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        with tempfile.TemporaryDirectory() as directory:
            playwright = context = None
            try:
                if standard_protected:
                    from browser_egress import browser_cgroup, check_filter
                    from playwright.async_api import async_playwright
                    group = browser_cgroup()
                    if not group:
                        raise RuntimeError('The standard WebRTC check requires its protected systemd scope.')
                    check_filter(group)
                    playwright = await async_playwright().start()
                    context = await playwright.chromium.launch_persistent_context(
                        str(Path(directory) / 'media'), headless=True,
                        executable_path=playwright.chromium.executable_path,
                        env={**os.environ, 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/nektome-browser-no-session-bus',
                             'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/nektome-browser-no-system-bus'},
                        proxy={'server': 'socks5://127.0.0.1:40000', 'bypass': 'localhost,127.0.0.1,[::1]'})
                    page = context.pages[0] if context.pages else await context.new_page()
                    cdp = await context.browser.new_browser_cdp_session()
                    try:
                        processes = (await cdp.send('SystemInfo.getProcessInfo'))['processInfo']
                        pid = next(item['id'] for item in processes if item['type'] == 'browser')
                        process_group = next(line[3:] for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines()
                                             if line.startswith('0::'))
                        if '/sys/fs/cgroup' + process_group != group:
                            raise RuntimeError('The standard WebRTC browser left its protected scope.')
                        check_filter(group)
                        arguments = Path(f'/proc/{pid}/cmdline').read_bytes().replace(bytes([0]), b' ').decode(errors='replace')
                        if re.search(r'--(?:force-)?webrtc-ip-handling-policy(?:=|\s)', arguments):
                            raise RuntimeError('The standard WebRTC check inherited a policy override.')
                    finally:
                        await cdp.detach()
                    print('No WebRTC command-line override; protected systemd scope retained.', flush=True)
                else:
                    await worker.start()
                    await worker.launch('media-qa', profile=Path(directory) / 'media', headless=True)
                    page = IPCPage(worker, 'media-qa')
                await page.goto(f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/')
                await page.locator('#run').click()
                deadline = asyncio.get_running_loop().time() + 25
                while asyncio.get_running_loop().time() < deadline:
                    observed = await page.locator('#result').inner_text()
                    if observed != 'pending':
                        result = json.loads(observed)
                        print('WebRTC media smoke: ' + json.dumps(result, sort_keys=True), flush=True)
                        return bool(result.get('connected') and result.get('inboundPackets', 0) > 0
                                    and result.get('outboundPackets', 0) > 0 and result.get('inboundBytes', 0) > 0)
                    await asyncio.sleep(.1)
                raise TimeoutError('Local WebRTC media check did not finish.')
            finally:
                await worker.close()
                if context:
                    await context.close()
                if playwright:
                    await playwright.stop()
    finally:
        await worker.close()
        await runner.cleanup()


async def run():
    await unit()
    await backoff()
    await queue_retry()
    with tempfile.TemporaryDirectory() as directory:
        await fixture(directory)


def standard_protected_smoke():
    if sys.platform != 'linux':
        raise RuntimeError('The protected standard WebRTC check is available on Linux only.')
    from browser_egress import browser_cgroup, check_filter
    group = browser_cgroup()
    if not group:
        command = ['/usr/bin/systemd-run', '--quiet', '--scope',
                   '--unit=nektome-browser-' + uuid.uuid4().hex + '.scope',
                   '--property=IPAddressDeny=any', '--property=IPAddressAllow=localhost',
                   '--', sys.executable, str(Path(__file__).resolve()), '--webrtc-standard-protected']
        return subprocess.run(command, check=False).returncode
    check_filter(group)
    return 0 if asyncio.run(media_smoke(standard_protected=True)) else 1


if __name__ == '__main__':
    if sys.argv[1:] == ['--webrtc-smoke']:
        raise SystemExit(0 if asyncio.run(media_smoke()) else 1)
    if sys.argv[1:] == ['--webrtc-standard-protected']:
        raise SystemExit(standard_protected_smoke())
    asyncio.run(run())
