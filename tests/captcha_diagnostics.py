import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from browser_ipc import BrowserWorker, IPCPage
from network_diagnostics import report, captcha_timeline
from session_diagnostics import SessionJournal


def timeline_guards():
    def event(kind,ms,**fields):
        return dict(event='network.'+kind,elapsed_ms=ms,run='local',source='page',**fields)
    events = [event('action',0,action_name='navigate'),event('captcha_shown',100,episode=1),
              event('captcha_hidden',200,episode=1),event('request',300,method='GET',url='http://fixture.test/between'),
              event('captcha_confirmation',400,mark='captcha-2-shown'),event('ban_observed',500),
              event('response_content',10000,received_elapsed_ms=450,status=403,blocking_notice=True,
                    url='http://fixture.test/decision',details=dict(message='Access blocked'))]
    timeline = captcha_timeline(events)[0]
    assert timeline['milestones_ms']['first_passed_operator_report'] is None
    assert timeline['between_first_and_second']['anchor']=='hidden-with-unknown-outcome'
    assert timeline['milestone_evidence']['second']=='operator-report'
    assert timeline['milestones_ms']['second_captcha']==400
    assert timeline['ban_response_candidates'][0]['received_elapsed_ms']==450
    print('PASS: hidden CAPTCHA never implies successful verification; manual second-appearance evidence stays explicit; late content reads use the actual response receipt time.')


async def run_case(directory,origin,blocked):
    journal = SessionJournal(directory,mode='captcha-blocked' if blocked else 'captcha-clean')
    worker = BrowserWorker(journal)
    profile = tempfile.TemporaryDirectory(prefix='captcha-fixture-profile-')
    def forbidden(*args,**kwargs):
        raise AssertionError('Python attempted outbound network traffic')
    try:
        with patch.object(socket.socket,'connect',forbidden),patch.object(socket.socket,'connect_ex',forbidden):
            await worker.start()
            await worker.launch('captcha-test',profile=profile.name,headless=True,diagnostics=True)
            await IPCPage(worker,'captcha-test').goto(f'{origin}/page?blocked={int(blocked)}')
            await asyncio.sleep(2.1)
            await worker.call('diagnostic_mark',dict(session='captcha-test',name='captcha-1-passed'))
            await asyncio.sleep(2.1)
            if not blocked:
                await worker.call('diagnostic_mark',dict(session='captcha-test',name='captcha-2-passed'))
            await asyncio.sleep(1.1)
    finally:
        await worker.close()
        journal.close()
        profile.cleanup()
    text = journal.path.read_text(encoding='utf-8')
    assert not any(value in text for value in ('PRIVATE_INITIAL','PRIVATE_AFTER_FIRST','PRIVATE_BETWEEN','PRIVATE_FINAL','PRIVATE_AUTH','PRIVATE_DIAGNOSTIC'))
    data = [json.loads(line) for line in text.splitlines()]
    shown = [item for item in data if item['event']=='network.captcha_shown']
    assert [item['episode'] for item in shown]==[1,2],shown
    storage = [entry for item in data if item['event']=='network.storage_snapshot' for entry in item['entries'] if entry['name']=='fixture']
    assert len({entry['identity'] for entry in storage})>=2
    result = report([journal.path])
    timelines = result['captcha_timeline']
    assert len(timelines)==1,timelines
    timeline = timelines[0]
    assert timeline['milestones_ms']['first_passed_operator_report'] is not None
    assert any(item['event']=='network.response' and item.get('url','').endswith('/first-pass')
               for item in timeline['first_transition_window']['events'])
    assert any(item['event']=='network.request' and item['url'].endswith('/between') for item in timeline['between_first_and_second']['events'])
    assert timeline['intervals_seconds']['entry_to_first'] is not None
    assert timeline['intervals_seconds']['first_passed_to_second'] is not None
    if blocked:
        assert timeline['outcome']=='ban-observed'
        assert timeline['intervals_seconds']['second_to_ban'] is not None
        candidate = next(item for item in timeline['ban_response_candidates'] if item['url'].endswith('/decision'))
        assert candidate['status']==403 and 'blocked' in candidate['details']['message']
        assert any(field['name']=='server' and field['value']=='fixture-server' for field in candidate['response_fields'])
        assert timeline['socket_notice_candidates']
    else:
        assert timeline['outcome']=='ban-not-observed-in-window' and not timeline['ban_response_candidates']
    return journal.path


async def run(directory):
    timeline_guards()
    async def page(request):
        blocked = request.query.get('blocked')=='1'
        text = '''<!doctype html><title>Local CAPTCHA fixture</title><div id="mask_cap" hidden>Local test widget</div>
        <script>
        const blocked=BLOCKED;
        const widget=document.querySelector('#mask_cap');
        const ws=new WebSocket('ws://'+location.host+'/socket?blocked='+Number(blocked));
        setTimeout(()=>widget.hidden=false,150);
        setTimeout(()=>{widget.hidden=true;fetch('/first-pass');},1400);
        setTimeout(()=>fetch('/between',{headers:{Authorization:'Bearer PRIVATE_AUTH'}}),2250);
        setTimeout(()=>widget.hidden=false,2800);
        setTimeout(()=>fetch('/decision?blocked='+Number(blocked)).then(r=>r.json()).then(result=>{
            if(result.blocked){const d=document.createElement('div');d.className='banPopup';d.textContent='БАН';document.body.appendChild(d);}
            else widget.hidden=true;
        }),3350);
        </script>'''.replace('BLOCKED','true' if blocked else 'false')
        response = web.Response(text=text,content_type='text/html')
        response.set_cookie('fixture','PRIVATE_INITIAL')
        return response
    async def first(request):
        response = web.json_response(dict(ok=True))
        response.set_cookie('fixture','PRIVATE_AFTER_FIRST')
        return response
    async def between(request):
        response = web.json_response(dict(status='waiting'))
        response.set_cookie('fixture','PRIVATE_BETWEEN')
        return response
    async def decision(request):
        blocked = request.query.get('blocked')=='1'
        response = web.json_response(dict(blocked=blocked,status='blocked' if blocked else 'ok',
            message='Access blocked by local test policy' if blocked else 'Local success',
            token='PRIVATE_DIAGNOSTIC'),status=403 if blocked else 200,headers={'Server':'fixture-server'})
        response.set_cookie('fixture','PRIVATE_FINAL')
        return response
    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await asyncio.sleep(3.4)
        if request.query.get('blocked')=='1':
            await ws.send_json(dict(error=dict(code='BANNED',message='Access blocked by local test',token='PRIVATE_DIAGNOSTIC')))
        await ws.close(code=1008 if request.query.get('blocked')=='1' else 1000)
        return ws
    app = web.Application()
    app.router.add_get('/page',page)
    app.router.add_get('/first-pass',first)
    app.router.add_get('/between',between)
    app.router.add_get('/decision',decision)
    app.router.add_get('/socket',websocket)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    try:
        clean = await run_case(directory,origin,False)
        blocked = await run_case(directory,origin,True)
        result = report([blocked],[clean])
        assert result['captcha_comparison']['current']['outcomes']=={'ban-observed':1}
        assert result['captcha_comparison']['baseline']['outcomes']=={'ban-not-observed-in-window':1}
        result['fixture_notice']='Local synthetic CAPTCHA/ban fixtures only. No Nekto.me session or real conversation was started.'
        output = Path(directory)/'captcha-comparison.report.json'
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'PASS: two visible CAPTCHA episodes, explicit first-pass mark, requests between episodes, non-replayable storage changes, sanitized HTTP 403 and socket ban notices, and clean/blocked comparison. Report: {output}',flush=True)
    finally:
        await runner.cleanup()


if __name__=='__main__':
    if '--output' in sys.argv:
        destination = Path(sys.argv[sys.argv.index('--output')+1]).resolve()
        destination.mkdir(parents=True,exist_ok=True)
        asyncio.run(run(destination))
    else:
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(run(directory))
