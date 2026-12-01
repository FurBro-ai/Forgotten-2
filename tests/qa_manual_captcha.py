import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from browser_ipc import BrowserWorker, IPCPage, WorkerCommandError, runtime_paths
from session_diagnostics import SessionJournal
from qa_console import operator_console


def test_gate_unit():
    node,_=runtime_paths()
    script=r"""
const assert=require('node:assert/strict');
const {ManualCaptchaGate}=require('./qa_manual_captcha.cjs');
const events=[];
let visible=true,checked=false,challenge=false,clock=0,reads=0;
const page={url:()=> 'https://fixture.test/page?private=PRIVATE'};
(async()=>{
const gate=new ManualCaptchaGate(page,'qa',(name,source,data)=>events.push({name,...data}));
gate.now=()=>clock;
gate.read=async()=>{reads++;return {visible:visible?1:0,present:visible||challenge,verified:visible&&checked&&!challenge,
 challenge_visible:challenge,frames:[{index:0,url:'https://fixture.test/anchor',aria_checked:String(checked)}]};};
assert.equal(gate.timeoutMs,120000);
assert.equal(gate.pollIntervalMs,2000);
assert.equal(gate.retryMs,5000);
await Promise.all([gate.refresh(),gate.refresh(),gate.refresh()]);
assert.equal(events.filter(e=>e.name==='qa.captcha_detected').length,1);
assert.equal(reads,1);
clock=1999;await gate.refresh();assert.equal(reads,1);
clock=2000;await gate.refresh();assert.equal(reads,2);
const first=gate.task;
clock=120000;await gate.refresh();
assert.equal(gate.state().status,'timed-out');
assert.equal((await first).status,'timed-out');
visible=false;clock=124999;await gate.refresh();assert.equal(reads,2);
clock=125000;await gate.refresh();assert.equal(gate.state().status,'cleared');
visible=true;clock=127000;await gate.refresh();
assert.equal(gate.state().blocked,true);assert.notEqual(gate.task,first);
checked=true;await gate.refresh();assert.equal(gate.state().status,'waiting');
await gate.operatorCheck();assert.equal(gate.state().status,'passed');
assert.equal(events.find(e=>e.name==='qa.captcha_detected').timeout_seconds,120);
assert.equal(events.find(e=>e.name==='qa.captcha_detected').page_url,'https://fixture.test/page');
visible=false;challenge=true;clock+=2000;await gate.refresh();
assert.equal(gate.state().blocked,true);
clock+=120000;await gate.refresh();clock+=5000;await gate.refresh();
assert.equal(gate.state().status,'waiting');
assert.equal(events.filter(e=>e.name==='qa.captcha_retry').length,1);
const abandoned=gate.task;gate.reset();challenge=false;
assert.equal((await abandoned).status,'aborted');assert.equal(gate.state().status,'idle');
const oldCount=events.length;await gate.refresh();
assert.equal(gate.state().blocked,false);assert.equal(events.length,oldCount);
visible=true;checked=false;clock+=2000;await gate.refresh();gate.abort();
clock+=200000;checked=true;await gate.operatorCheck();
assert.equal(gate.state().status,'aborted');
gate.close();
console.log('PASS: virtual-clock checks cover 120s waiting, 2s polling, 5s retry, disappearance, active challenges, Enter rescan, terminal abort and navigation cancellation.');
})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result=subprocess.run([str(node),'-'],input=script,text=True,encoding='utf-8',capture_output=True,
                          cwd=Path(__file__).resolve().parents[1],timeout=10)
    assert result.returncode==0,result.stderr
    print(result.stdout.strip())


async def raw(worker,number,method,args,repeat=1):
    future=asyncio.get_running_loop().create_future()
    worker.pending[number]=future
    packet=json.dumps(dict(id=number,method=method,args=args)).encode()+b'\n'
    try:
        async with worker.write_lock:
            worker.process.stdin.write(packet*repeat)
            await worker.process.stdin.drain()
        return await asyncio.wait_for(future,5)
    finally:
        worker.pending.pop(number,None)


async def test_console():
    prompts=[]
    entered=asyncio.Event()
    commands=[]
    class Worker:
        closed=False
        sessions_closed=set()
        def __init__(self,source):
            self.qa_pending={source:dict(status='waiting',frames=[])}
        async def call(self,method,args,timeout):
            commands.append((method,args))
            self.qa_pending.clear()
            entered.set()
            return dict(blocked=False)
    workers=[Worker('one'),Worker('two')]
    launch=SimpleNamespace(waiting=True)
    entries=[(SimpleNamespace(manager=SimpleNamespace(worker=worker,launch_sequence=launch)),'') for worker in workers]
    def read(_):
        assert not launch.waiting, 'CAPTCHA console stole the browser launch Enter'
        return 'enter'
    stream=SimpleNamespace(isatty=lambda:True)
    task=asyncio.create_task(operator_console(entries,stream=stream,read_command=read,
                                             output=lambda text,**kwargs:prompts.append(text)))
    try:
        await asyncio.sleep(.15)
        assert not commands
        launch.waiting=False
        await asyncio.wait_for(entered.wait(),1)
        await asyncio.sleep(.05)
        assert len(commands)==2 and all(method=='recheck_manual_captcha' for method,_ in commands)
        assert any('Enter' in text for text in prompts)
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    print('PASS: one console reader rescans all paused windows, respects browser launch prompts and cancels without a blocked input thread.')


async def fixture(directory):
    control={'checked':False,'removed':False}
    seen=[]
    async def index(request):
        return web.Response(text="""<!doctype html><title>Local manual CAPTCHA fixture</title>
<iframe title="reCAPTCHA" src="/anchor?private=PRIVATE"></iframe>
<button id="step" onclick="fetch('/step')">Local step</button>
<script>fetch('/environment?webdriver='+navigator.webdriver);
setInterval(async()=>{const s=await fetch('/operator-state').then(r=>r.json());
if(s.removed)document.querySelector('iframe')?.remove();},100);</script>""",content_type='text/html')
    async def anchor(request):
        return web.Response(text="""<!doctype html><div id="recaptcha-anchor" aria-checked="false">Local checkbox</div>
<script>setInterval(async()=>{const s=await fetch('/operator-state').then(r=>r.json());
document.querySelector('#recaptcha-anchor').setAttribute('aria-checked',String(s.checked));},100);</script>""",content_type='text/html')
    async def step(request):
        seen.append('step')
        return web.Response(text='ok')
    async def environment(request):
        seen.append(('webdriver',request.query.get('webdriver')))
        return web.Response(text='ok')
    app=web.Application()
    app.router.add_get('/',index)
    app.router.add_get('/anchor',anchor)
    app.router.add_get('/step',step)
    app.router.add_get('/operator-state',lambda _:web.json_response(control))
    app.router.add_get('/environment',environment)
    runner=web.AppRunner(app)
    await runner.setup()
    server=web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    origin=f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    journal=SessionJournal(directory,mode='manual-qa-fixture')
    worker=BrowserWorker(journal)
    async def wait_detected(page):
        for _ in range(60):
            state=await page.read_call_status()
            if state.get('qa_captcha',{}).get('status')=='waiting':
                return state
            await asyncio.sleep(.1)
        raise AssertionError('CAPTCHA was not detected')
    try:
        await worker.start()
        with patch.dict('os.environ',{'QA_MODE':'true'}):
            await worker.launch('qa',profile=Path(directory)/'profile',headless=True)
        page=IPCPage(worker,'qa')
        await page.goto(origin)
        state=await wait_detected(page)
        assert state['attention']=='Пройдите капчу' and state['qa_captcha']['timeout_seconds']==120
        assert state['qa_captcha']['poll_seconds']==2 and 'qa' in worker.qa_pending
        try:
            await page.locator('#step').click()
        except WorkerCommandError:
            pass
        else:
            raise AssertionError('A step was dispatched before manual completion')
        assert 'step' not in seen
        pending=asyncio.create_task(page.wait_for_manual_captcha())
        control['checked']=True
        await asyncio.sleep(.3)
        assert not (await page.recheck_manual_captcha())['blocked']
        assert (await pending)['status']=='passed' and 'qa' not in worker.qa_pending
        await page.locator('#step').click()
        await asyncio.sleep(.2)
        assert seen.count('step')==1 and ('webdriver','true') in seen

        number=worker.sequence+1
        args=dict(session='qa',spec=dict(kind='css',selector='#step'),operation='click',timeout=4000)
        await raw(worker,number,'locator',args,repeat=2)
        worker.sequence=number
        await asyncio.sleep(.2)
        assert seen.count('step')==2
        await raw(worker,number,'locator',args)
        await asyncio.sleep(.1)
        assert seen.count('step')==2
        try:
            await raw(worker,number,'locator',dict(args,spec=dict(kind='css',selector='body')))
        except WorkerCommandError as exc:
            assert exc.kind=='ReplayConflict'
        else:
            raise AssertionError('Conflicting operation id was accepted')
        for _ in range(260):
            await worker.call('ping')
        try:
            await raw(worker,number,'locator',args)
        except WorkerCommandError as exc:
            assert exc.kind=='ReplayExpired'
        else:
            raise AssertionError('An expired operation was replayed')
        assert seen.count('step')==2

        control['checked']=False
        await worker.call('close',dict(session='qa'))
        await worker.launch('qa',profile=Path(directory)/'profile',headless=True,qa_mode=True)
        await page.goto(origin)
        await wait_detected(page)
        pending=asyncio.create_task(page.wait_for_manual_captcha())
        await asyncio.sleep(3.2)
        assert not pending.done()
        assert (await page.recheck_manual_captcha())['blocked']
        control['removed']=True
        await asyncio.sleep(.3)
        assert not (await page.recheck_manual_captcha())['blocked']
        assert (await pending)['status']=='cleared'
        assert seen.count('step')==2
        await page.locator('#step').click()
        await asyncio.sleep(.2)
        assert seen.count('step')==3
        control['removed']=False

        await worker.call('close',dict(session='qa'))
        await worker.launch('qa',profile=Path(directory)/'profile',headless=True,qa_mode=True)
        await page.goto(origin)
        await wait_detected(page)
        pending=asyncio.create_task(page.wait_for_manual_captcha())
        await asyncio.sleep(.2)
        await worker.call('close',dict(session='qa'))
        try:
            await pending
        except WorkerCommandError as exc:
            assert exc.kind=='ManualCaptchaRequired'
        else:
            raise AssertionError('A closed browser falsely completed the manual wait')
        assert not worker.qa_pending

        await worker.launch('qa',profile=Path(directory)/'profile',headless=True,qa_mode=False)
        await page.goto(origin)
        assert 'qa_captcha' not in await page.read_call_status()
    finally:
        await worker.close()
        journal.close()
        await runner.cleanup()
    text=journal.path.read_text(encoding='utf-8')
    records=[json.loads(line) for line in text.splitlines()]
    detected=[item for item in records if item['event']=='qa.captcha_detected']
    assert len(detected)==3
    assert all(item['message']=='captcha detected, QA mode: manual pass required' and item['timeout_seconds']==120 for item in detected)
    assert all(item['frames'][0]['url'].endswith('/anchor') and item['frames'][0]['aria_checked']=='false' for item in detected)
    assert 'PRIVATE' not in text
    assert any(item['event']=='qa.captcha_passed' for item in records)
    print('PASS: stock localhost Chrome logs safe iframe/aria metadata, supports Enter and disappearance, cancels on close, leaves QA_MODE=false unchanged and executes replayed commands once.')


if __name__=='__main__':
    test_gate_unit()
    asyncio.run(test_console())
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(fixture(directory))
