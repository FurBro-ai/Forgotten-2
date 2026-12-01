import asyncio
import hashlib
import json
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from browser_ipc import BrowserWorker, IPCPage, runtime_paths
from network_diagnostics import report
from session_diagnostics import SessionJournal


async def fixture_run(directory, version):
    seen = []
    script = f'window.fixtureVersion={version};'
    async def page(request):
        seen.append((request.path,dict(request.headers),dict(request.cookies)))
        response = web.Response(content_type='text/html',text='''<!doctype html><title>Local QA</title>
        <script src="/application.js"></script><div class="chat-step scan" hidden></div>
        <script>
        const socket=new WebSocket('ws://'+location.host+'/socket?token=PRIVATE_SOCKET');
        socket.onopen=()=>socket.send('PRIVATE_FRAME');
        fetch('/api/test?key=PRIVATE_QUERY',{method:'POST',headers:{'Authorization':'Bearer PRIVATE_AUTH','X-Test':'PRIVATE_FIELD'},body:'PRIVATE_BODY'});
        setTimeout(()=>{document.querySelector('.scan').hidden=false;},200);
        setTimeout(()=>{const d=document.createElement('div');d.id='mask_cap';d.textContent='Test CAPTCHA';document.body.appendChild(d);},1200);
        setTimeout(()=>{const d=document.createElement('div');d.className='banPopup';d.textContent='БАН';document.body.appendChild(d);},2400);
        </script>''')
        response.set_cookie('fixture','PRIVATE_COOKIE')
        if version==2:
            response.text += '<script src="/new.js"></script>'
        return response
    async def start(request):
        raise web.HTTPFound('/page')
    async def api(request):
        seen.append((request.path,dict(request.headers),dict(request.cookies)))
        return web.Response(status=403,headers={'Server':'cloudflare','Cf-Mitigated':'challenge','Cf-Ray':'PRIVATE_RAY'},text='PRIVATE_RESPONSE')
    async def ws(request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.receive()
        await socket.send_str('PRIVATE_RECEIVED')
        await asyncio.sleep(.3)
        await socket.close(code=1001,message=b'PRIVATE_REASON')
        return socket
    app = web.Application()
    app.router.add_get('/',start)
    app.router.add_get('/page',page)
    app.router.add_get('/application.js',lambda _:web.Response(text=script,content_type='application/javascript'))
    if version == 2:
        app.router.add_get('/new.js',lambda _:web.Response(text='window.newFixture=true;',content_type='application/javascript'))
    app.router.add_post('/api/test',api)
    app.router.add_get('/socket',ws)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    journal = SessionJournal(directory,mode=f'network-test-{version}')
    worker = BrowserWorker(journal)
    def forbidden(*args,**kwargs):
        raise AssertionError('Python attempted an outbound network connection')
    try:
        with patch.object(socket.socket,'connect',forbidden),patch.object(socket.socket,'connect_ex',forbidden):
            await worker.start()
            await worker.launch('qa',profile=Path(directory)/f'profile-{version}',headless=True,diagnostics=True)
            await IPCPage(worker,'qa').goto(origin)
            await asyncio.sleep(3.3)
            await worker.call('diagnostic_mark',dict(session='qa',name='test-start'))
    finally:
        await worker.close()
        journal.close()
        await runner.cleanup()
    text = journal.path.read_text(encoding='utf-8')
    data = [json.loads(line) for line in text.splitlines()]
    assert not any(secret in text for secret in ['PRIVATE_SOCKET','PRIVATE_FRAME','PRIVATE_QUERY','PRIVATE_AUTH','PRIVATE_FIELD',
        'PRIVATE_BODY','PRIVATE_COOKIE','PRIVATE_RAY','PRIVATE_RESPONSE','PRIVATE_RECEIVED','PRIVATE_REASON'])
    events = [item for item in data if item['event'].startswith('network.')]
    assert any(item['event']=='network.request' and item['method']=='POST' and item['url'].endswith('/api/test') for item in events)
    extra = [item for item in events if item['event']=='network.request_extra']
    assert any(field['name']=='authorization' and field['value']=='[redacted]' for item in extra for field in item['request_fields'])
    assert any(field['name']=='cookie' and field['value']=='[redacted]' for item in extra for field in item['request_fields'])
    assert any(item['event']=='network.response' and item['redirect'] and item['status']==302 for item in events)
    assert any(item['event']=='network.response' and 'cloudflare-challenge-response' in item['markers'] for item in events)
    assert any(item['event']=='network.script' and item.get('sha256')==hashlib.sha256(script.encode()).hexdigest() for item in events)
    assert any(item['event']=='network.page_state' and item['ban'] and item['since_navigation_ms']>=2400 for item in events)
    assert any(item['event']=='network.page_state' and 'visible-captcha-container' in item['markers'] for item in events)
    closed = next(item for item in events if item['event']=='network.websocket_close')
    assert closed['sent_frames']>=1 and closed['received_frames']>=1
    assert closed['close_code']==1001 if closed['code_available'] else closed['close_code'] is None
    assert all('Chrome/' in headers.get('User-Agent','') for _,headers,_ in seen)
    assert any(cookies.get('fixture')=='PRIVATE_COOKIE' for _,_,cookies in seen)
    assert not worker.pending
    return journal.path,data,origin


def compare_tests(directory,paths):
    first,data1,url1 = paths[0]
    second,data2,url2 = paths[1]
    normalized = Path(directory)/'normalized.jsonl'
    normalized.write_text('\n'.join(json.dumps(item,ensure_ascii=False).replace(url2,url1) for item in data2),encoding='utf-8')
    value = report([normalized],[first])
    assert value['comparison']['available'] and value['comparison']['detailed_baseline_present']
    assert len(value['comparison']['changed_script_content'])==1
    assert any(url.endswith('/new.js') for url in value['comparison']['scripts_observed_only_in_current'])
    assert any(url.endswith('/new.js') for _,url,_ in value['comparison']['requests_observed_only_in_current'])
    assert not value['tls_fingerprint']['available']
    assert {item['kind'] for item in value['first_detections']}=={'ban','challenge'}
    assert value['response_statuses']['403']==1 and not value['invalid_lines'] and not value['journal_dropped']
    old = Path(directory)/'legacy.jsonl'
    old.write_text(json.dumps(dict(event='http.error_status',status=403,time='2026-01-01T00:00:00Z',run='old'))+'\n',encoding='utf-8')
    legacy = report([second],[old])
    assert legacy['comparison']['available'] and not legacy['comparison']['detailed_baseline_present']
    assert not legacy['comparison']['scripts_observed_only_in_current']
    assert not legacy['comparison']['requests_observed_only_in_current']
    print('PASS: before/after script hashes compare on the same endpoint; detection timings/statuses reported; sparse old logs never imply new requests or a known ban cause.')


def redaction_test(directory):
    journal = SessionJournal(directory)
    journal.emit('network.request',request_fields=[dict(name='authorization',value='PRIVATE'),dict(name='cookie',value='PRIVATE'),
        dict(name='x-test',value='PRIVATE'),dict(name='user-agent',value='Chrome/QA'),dict(name='referer',value='https://user:PRIVATE@fixture.test/a?token=PRIVATE')])
    journal.close()
    value = json.loads(journal.path.read_text(encoding='utf-8').splitlines()[1])
    assert 'PRIVATE' not in journal.path.read_text(encoding='utf-8')
    assert value['request_fields'][0]['name']=='authorization'
    assert value['request_fields'][3]['value']=='Chrome/QA'
    print('PASS: Python journal independently redacts restricted field values while retaining field names and normal browser metadata.')


async def cdp_unit(directory):
    node,_ = runtime_paths()
    script = r'''
const {NetworkDiagnostics,diagnosticContent}=require('./browser_network_diagnostics.cjs');
if(diagnosticContent('{"blocked":false,"banned":false,"status":"ok"}','application/json').blocking_notice) throw Error('False fields became a blocking notice');
if(!diagnosticContent('{"blocked":true}','application/json').blocking_notice) throw Error('Actual block not recognized');
const events=[];
const handlers={};
const cdp={on:(name,fn)=>handlers[name]=fn,send:async()=>({}),detach:async()=>{}};
const page={context:()=>({newCDPSession:async()=>cdp,browser:()=>({version:()=> 'QA'})}),once:()=>{},isClosed:()=>true};
(async()=>{
const d=new NetworkDiagnostics(page,'fixture',(event,source,fields)=>events.push({event,source,...fields}));
await d.start();d.action('navigate');
handlers['Network.responseReceived']({requestId:'tls',response:{url:'https://fixture.test/',status:200,protocol:'h2',headers:{server:'QA'},securityDetails:{protocol:'TLS 1.3',cipher:'AES_128_GCM',keyExchangeGroup:'X25519'}}});
handlers['Network.webSocketCreated']({requestId:'ws',url:'wss://fixture.test/socket'});
handlers['Network.webSocketFrameReceived']({requestId:'ws',response:{opcode:8,payloadData:Buffer.from([3,232]).toString('base64')}});
handlers['Network.webSocketClosed']({requestId:'ws'});
await d.close();console.log(JSON.stringify(events));
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    proc = await asyncio.create_subprocess_exec(str(node),'-',cwd=Path(__file__).resolve().parents[1],
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    output,error = await proc.communicate(script.encode())
    assert proc.returncode==0,error.decode()
    events = json.loads(output)
    response = next(item for item in events if item['event']=='network.response')
    assert response['protocol']=='h2' and response['tls']['protocol']=='TLS 1.3'
    assert next(item for item in events if item['event']=='network.websocket_close')['close_code']==1000
    print('PASS: CDP fixture preserves negotiated TLS/HTTP2 and decodes an exposed close frame; no client TLS fingerprint is invented.')


async def run():
    temporary = tempfile.TemporaryDirectory()
    try:
        directory = str(Path(sys.argv[sys.argv.index('--output')+1]).resolve()) if '--output' in sys.argv else temporary.name
        Path(directory).mkdir(parents=True,exist_ok=True)
        redaction_test(directory)
        await cdp_unit(directory)
        paths = [await fixture_run(directory,version) for version in (1,2)]
        compare_tests(directory,paths)
        if '--output' in sys.argv:
            for index,(path,_,_) in enumerate(paths):
                result = report([path],[paths[0][0]] if index else [])
                path.with_suffix('.report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(f'Local fixture logs retained: {directory}')
    finally:
        temporary.cleanup()
    print('PASS: real Chrome passive diagnostics capture localhost redirects, POST metadata, challenge evidence, dynamic CAPTCHA/ban, external script hashes and WebSocket lifetime; secrets remain absent and all browsers close.')


if __name__=='__main__':
    asyncio.run(run())
