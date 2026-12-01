import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from browser_ipc import BrowserWorker, IPCPage, runtime_paths
from fingerprint_diagnostics import FingerprintLog
from session_diagnostics import SessionJournal


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]


def journal_test(directory):
    path = Path(directory) / 'logs/sessions'
    journal = SessionJournal(path, secrets=['PRIVATE_VALUE'])
    native = dict(webdriver=True, webgl_vendor='Native vendor', webgl_renderer='Native renderer', canvas_hash='a'*64,
                  hardwareConcurrency=8, deviceMemory=8, languages=['ru-RU'], userAgent='Chrome QA', timezone='UTC')
    def capture(number, profile='profile-A', values=None):
        journal.emit('fingerprint.capture', source='qa', fingerprint=dict(schema=1, id=str(number), source='qa',
                     profile=profile, native=values if values is not None else native.copy(), errors={},
                     url='https://user:PRIVATE_VALUE@nekto.me/page?token=PRIVATE_VALUE'))
    capture(1)
    capture(2, 'profile-B', dict(native, webgl_renderer='Other browser renderer'))
    capture(3)
    capture(4, values=dict(native, webgl_renderer='New native renderer'))
    journal.pending.join()
    journal.close()
    records = read_jsonl(path.parent / 'fingerprint.jsonl')
    assert len(records) == 4
    changed = [item for item in read_jsonl(journal.path) if item['event'] == 'fingerprint.changed']
    assert len(changed) == 1 and changed[0]['fields'] == ['webgl_renderer']
    assert changed[0]['previous_id'] == '3' and changed[0]['fingerprint_id'] == '4'
    assert 'PRIVATE' not in json.dumps(records)
    second = SessionJournal(path)
    second.emit('fingerprint.capture', source='renamed-qa', fingerprint=dict(schema=1, id='5', profile='profile-A',
                source='renamed-qa', native=native, errors={}))
    second.pending.join()
    second.close()
    assert any(item['event'] == 'fingerprint.changed' and item['previous_id'] == '4' for item in read_jsonl(second.path))
    failing = FingerprintLog(Path(directory) / 'failed', lambda *args, **kwargs: None)
    with patch('fingerprint_diagnostics.Path.open', side_effect=PermissionError('denied')):
        failing.write(records[0])
    assert failing.failed
    print('PASS: one JSONL record per capture, per-profile comparison across restarts, secret stripping and nonfatal file failure.')


async def observer_unit():
    node, _ = runtime_paths()
    script = r'''
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {FingerprintObserver}=require('./browser_fingerprint.cjs');
const {BrowserTransport}=require('./browser_transport.cjs');
(async()=>{
const page=new EventEmitter();page.mainFrame=()=>page;let address='https://other.invalid/';page.url=()=>address;
let reads=0;page.evaluate=async()=>{reads++;return {native:{webdriver:true,hardwareConcurrency:8},errors:{}}};
const events=[];const observer=new FingerprintObserver(page,'qa','profile',(name,source,data)=>events.push({name,...data}));
await observer.capture('document-ready');assert.equal(reads,0);
address='https://nekto.me.local.invalid/';await observer.capture('document-ready');assert.equal(reads,0);
address='https://nekto.me/page?token=PRIVATE';page.emit('framenavigated',page);page.emit('domcontentloaded');await observer.chain;
await observer.socketConnected();assert.equal(reads,1);
await observer.socketConnected();assert.equal(reads,2);
assert(events.every(item=>!JSON.stringify(item).includes('PRIVATE')));
assert.equal(events[1].fingerprint.cause,'websocket-reconnected');
let resolve;page.evaluate=()=>new Promise(done=>resolve=done);
const pending=observer.capture('manual-test');await Promise.resolve();page.emit('framenavigated',page);
resolve({native:{webdriver:true},errors:{}});await pending;
assert.equal(observer.latest.errors.capture,'DocumentReplaced');
const transport=new BrowserTransport(page,'qa',(name,source,data)=>events.push({name,...data}));
transport.fingerprint=observer;
transport.onSocketOpen({requestId:'a',url:'wss://nekto.me/socket'});
const bytes=Buffer.alloc(2);bytes.writeUInt16BE(1008);
transport.onSocketFrame({requestId:'a',response:{opcode:8,payloadData:bytes.toString('base64')}},'received');
transport.onSocketClose({requestId:'a'});transport.incident('page-restriction',{attention:'Бан'});
const ban=events.at(-1);assert.equal(ban.last_session_close.close_code,1008);assert.equal(ban.ban_observed,true);
assert.equal(ban.fingerprint.id,observer.latest.id);
observer.close();assert.equal(page.listenerCount('domcontentloaded'),0);
console.log('PASS: source allowlist, no duplicate first handshake, fresh reconnect sample, document replacement and exact known close code in restriction context.');
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    process = await asyncio.create_subprocess_exec(str(node), '-', stdin=asyncio.subprocess.PIPE,
                                                  stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    output, error = await process.communicate(script.encode())
    assert process.returncode == 0, error.decode()
    print(output.decode().strip())


async def fixture(directory):
    observations = []
    channels = []
    visits = []
    html = '''<!doctype html><meta charset="utf-8"><title>Fingerprint local QA</title>
<button id="ban" onclick="document.querySelector('.banPopup').hidden=false;channel.close(4003,'PRIVATE_REASON')">Local ban fixture</button>
<button id="reconnect" onclick="channel.close(1000);channel=new WebSocket('ws://'+location.host+'/socket?token=PRIVATE_RECONNECT')">Local reconnect fixture</button>
<div class="banPopup" hidden>БАН</div>
<script>
const initial={webdriver:navigator.webdriver,cores:navigator.hardwareConcurrency,memory:navigator.deviceMemory,
canvas:HTMLCanvasElement.prototype.toDataURL,gl:WebGLRenderingContext.prototype.getParameter};
let channel=new WebSocket('ws://'+location.host+'/socket?token=PRIVATE_QUERY');
setTimeout(()=>fetch('/evidence',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
webdriver:navigator.webdriver,cores:navigator.hardwareConcurrency,memory:navigator.deviceMemory,
unchanged:initial.canvas===HTMLCanvasElement.prototype.toDataURL&&initial.gl===WebGLRenderingContext.prototype.getParameter,
dom_nodes:document.querySelectorAll('*').length,canvas_nodes:document.querySelectorAll('canvas').length})}),300);
</script>'''
    async def index(request):
        visits.append(request.path)
        return web.Response(text=html, content_type='text/html')
    async def evidence(request):
        observations.append(await request.json())
        return web.Response(text='ok')
    async def socket(request):
        channel = web.WebSocketResponse()
        channels.append(channel)
        await channel.prepare(request)
        await channel.send_str('PRIVATE_CONVERSATION')
        async for _ in channel:
            pass
        return channel
    app = web.Application()
    app.router.add_get('/', index)
    app.router.add_get('/socket', socket)
    app.router.add_post('/evidence', evidence)
    runner = web.AppRunner(app)
    http_loop = asyncio.SelectorEventLoop()
    thread = threading.Thread(target=http_loop.run_forever, daemon=True)
    thread.start()
    async def start_http():
        await runner.setup()
        server = web.TCPSite(runner, '127.0.0.1', 0)
        await server.start()
        return server._server.sockets[0].getsockname()[1]
    port = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(start_http(), http_loop))
    journal = SessionJournal(Path(directory) / 'logs/sessions')
    worker = BrowserWorker(journal)
    try:
        await worker.start()
        await worker.launch('qa', profile=Path(directory) / 'profile', headless=True)
        page = IPCPage(worker, 'qa')
        await page.goto(f'http://127.0.0.1:{port}/?token=PRIVATE_QUERY')
        for _ in range(100):
            if journal.counts['fingerprint.capture'] >= 1 and observations:
                break
            await asyncio.sleep(.05)
        for _ in range(5):
            await page.read_call_status()
        await asyncio.to_thread(journal.pending.join)
        records = read_jsonl(Path(directory) / 'logs/fingerprint.jsonl')
        assert len(records) == 1, records
        first = records[0]
        assert first['cause'] == 'document-ready' and first['native']['webdriver'] is True
        assert len(first['native']['canvas_hash']) == 64
        assert first['native']['webgl_vendor'] and first['native']['webgl_renderer']
        assert observations[0]['unchanged'] and observations[0]['canvas_nodes'] == 0
        assert first['native']['hardwareConcurrency'] == observations[0]['cores']
        await page.reload()
        for _ in range(100):
            if journal.counts['fingerprint.capture'] >= 2 and len(observations) >= 2:
                break
            await asyncio.sleep(.05)
        await asyncio.to_thread(journal.pending.join)
        records = read_jsonl(Path(directory) / 'logs/fingerprint.jsonl')
        assert len(records) == 2
        assert records[0]['native'] == records[1]['native']
        assert journal.counts['fingerprint.changed'] == 0
        await page.locator('#reconnect').click()
        for _ in range(100):
            if journal.counts['fingerprint.capture'] >= 3:
                break
            await asyncio.sleep(.05)
        await asyncio.to_thread(journal.pending.join)
        records = read_jsonl(Path(directory) / 'logs/fingerprint.jsonl')
        assert len(records) == 3
        assert records[-1]['cause'] == 'websocket-reconnected'
        assert records[-1]['native'] == records[0]['native']
        await page.locator('#ban').click()
        assert (await page.read_call_status())['attention'] == 'Бан'
        for _ in range(100):
            await asyncio.to_thread(journal.pending.join)
            entries = read_jsonl(journal.path)
            incidents = [row for row in entries if row['event'] == 'session.incident' and row.get('ban_observed')]
            if any(row.get('last_session_close') for row in incidents):
                break
            await asyncio.sleep(.05)
        assert any(row['fingerprint']['id'] == records[-1]['id'] for row in incidents)
        closure = next(row['last_session_close'] for row in incidents if row.get('last_session_close'))
        for _ in range(100):
            await asyncio.to_thread(journal.pending.join)
            entries = read_jsonl(journal.path)
            final = [row['last_session_close'] for row in entries if row['event'] == 'session.incident' and row.get('ban_observed') and row.get('last_session_close')]
            if final and final[-1]['time'] >= closure['time'] and final[-1].get('fingerprint_id') == records[-1]['id']:
                closure = final[-1]
                break
            await asyncio.sleep(.05)
        assert closure['close_code'] in (4003, None)
        assert closure['code_available'] == (closure['close_code'] is not None)
        assert closure['fingerprint_id'] == records[-1]['id']
        assert len(visits) == 2
        assert all(item['unchanged'] and item['webdriver'] is True for item in observations)
        assert 'PRIVATE' not in json.dumps(entries) and 'PRIVATE' not in json.dumps(records)
    finally:
        await worker.close()
        journal.close()
        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(runner.cleanup(), http_loop))
        finally:
            http_loop.call_soon_threadsafe(http_loop.stop)
            thread.join(timeout=5)
            if not thread.is_alive():
                http_loop.close()
    print('PASS: real localhost Chrome writes one snapshot per document connection, preserves DOM/prototypes/native values, keeps stable hashes across reload and attaches latest snapshot plus actual/unknown close code to ban events.')


async def run():
    with tempfile.TemporaryDirectory() as directory:
        await asyncio.to_thread(journal_test, directory)
    await observer_unit()
    with tempfile.TemporaryDirectory() as directory:
        await fixture(directory)


if __name__ == '__main__':
    asyncio.run(run())
