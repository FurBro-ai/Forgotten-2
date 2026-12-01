import asyncio
from collections import defaultdict
import json
import logging
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import numpy as np
import session_compare
from session_diagnostics import SessionJournal, DiagnosticLogHandler, DiagnosticCaptureFilter, PlaywrightObserver, safe_url, summarize, watch_runtime
from system_audio_bridge import SystemAudioBridge, ProjectAudioBridge


class Events:
    def __init__(self, **attrs):
        self.handlers = defaultdict(list)
        self.__dict__.update(attrs)

    def on(self, name, callback):
        self.handlers[name].append(callback)

    def fire(self, name, *args):
        for callback in self.handlers[name]:
            callback(*args)


def records(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]


def test_journal(directory):
    secret = 'QA_PRIVATE_TOKEN_ABC'
    journal = SessionJournal(directory, secrets=[secret], capacity=4096)
    for _ in range(20):
        journal.change('browser.state', 'one', state='idle')
    journal.emit('http.error', url='https://name:password@example.test/api?token=private#secret',
                 message=f'failure {secret} https://example.test/?auth=private',
                 headers={'Cookie':'secret'}, body='private', latency=float('inf'))
    def writer(number):
        for index in range(100):
            journal.emit('concurrent', number=number, index=index)
    threads = [threading.Thread(target=writer, args=(index,)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    handler = DiagnosticLogHandler(journal)
    error = RuntimeError('voice failure')
    error.code = 1006
    handler.emit(logging.LogRecord('discord.voice_state', logging.ERROR, '', 0, 'voice closed', (), (type(error),error,None)))
    journal.close()
    journal.close()
    data = records(journal.path)
    text = journal.path.read_text(encoding='utf-8')
    assert secret not in text and 'token=private' not in text and 'Cookie' not in text and 'password@' not in text
    assert len([item for item in data if item['event']=='concurrent']) == 400
    assert len([item for item in data if item['event']=='browser.state']) == 1
    assert next(item for item in data if item['event']=='http.error')['latency'] is None
    assert data[-1]['event']=='session.end' and all(item['time'].endswith('+00:00') for item in data)
    summary = summarize([journal.path])
    assert summary['close_codes']=={'1006':1} and not summary['invalid_lines'] and not journal.worker.is_alive()
    assert safe_url('https://user:pwd@test.local/a?access=secret#fragment') == 'https://test.local/a'
    print('PASS: concurrent logs drain completely, state changes coalesce, secrets are stripped, UTC timestamps and known close codes survive, and shutdown is idempotent.')


def test_raw_and_rotation(directory):
    journal=SessionJournal(directory,mode='raw')
    capture=DiagnosticCaptureFilter(journal)
    handler=DiagnosticLogHandler(journal)
    coalesce=main.VoiceReconnectLogFilter()
    for _ in range(3):
        error=main.discord.ConnectionClosed(SimpleNamespace(close_code=1006),shard_id=None,code=1006)
        record=logging.LogRecord('discord.voice_state',logging.ERROR,'',0,
                                 'Disconnected from voice... Reconnecting in %.2fs.',(.65,),(type(error),error,None))
        assert capture.filter(record)
        if coalesce.filter(record):
            handler.emit(record)
    journal.close()
    data=records(journal.path)
    assert len([item for item in data if item['event']=='runtime.log'])==3
    assert summarize([journal.path])['close_codes']=={'1006':3}
    journal=SessionJournal(directory,mode='rotation',max_bytes=1000)
    for number in range(100):
        journal.emit('data',number=number)
    journal.close()
    files=list(Path(directory).glob(journal.path.name+'*'))
    assert 2<=len(files)<=4
    assert all(records(path) for path in files)
    assert records(journal.path)[-1]['event']=='session.end'
    print('PASS: all repeated voice closures reach disk before console coalescing, each is logged once, and bounded rotation leaves valid JSONL with a final session record.')


def test_observer(directory):
    journal = SessionJournal(directory, mode='playwright')
    observer = PlaywrightObserver(journal, 'fixture')
    page = Events(main_frame=object())
    observer.attach(page)
    observer.attach(page)
    assert len(page.handlers['websocket'])==1
    request = SimpleNamespace(url='https://example.test/private?token=secret', method='POST', failure='net::ERR_CONNECTION_RESET')
    class Request:
        url, method, failure = request.url, request.method, request.failure
    request = Request()
    page.fire('request', request)
    page.fire('response', SimpleNamespace(status=429, request=request, url=request.url))
    page.fire('requestfailed', request)
    assert not observer.requests
    socket = Events(url='wss://example.test/session?token=secret')
    page.fire('websocket', socket)
    socket.fire('framesent', 'PRIVATE_FRAME')
    socket.fire('framereceived', b'PRIVATE_AUDIO')
    socket.fire('socketerror', 'connection reset')
    socket.fire('close', socket)
    page.fire('close')
    assert not observer.sockets and not observer.pages
    journal.close()
    text = journal.path.read_text(encoding='utf-8')
    assert 'PRIVATE_FRAME' not in text and 'PRIVATE_AUDIO' not in text and 'token=secret' not in text
    closed = next(item for item in records(journal.path) if item['event']=='site.websocket_close')
    assert closed['close_code'] is None and not closed['code_available']
    assert closed['sent_frames']==closed['received_frames']==1
    assert not any(name.startswith('route') for name in page.handlers)
    print('PASS: Playwright observes HTTP failure/429 and socket lifecycle without recording frames, inventing close codes, duplicate hooks, or request interception.')


async def test_browser_runtime(directory):
    journal = SessionJournal(directory)
    class Socket:
        closed = False
        close_code = 1006
        def __aiter__(self):
            return self
        async def __anext__(self):
            await asyncio.sleep(0)
            raise StopAsyncIteration
        async def send_json(self, *args):
            raise TimeoutError('control handshake expired')
    socket = Socket()
    with patch.object(main, 'session_journal', journal):
        page = main.FirefoxPage(SimpleNamespace(), socket, lambda *_:None)
        await page.reader
        try:
            await page.command('browsingContext.navigate', {'url':'https://test.local/?token=secret'})
        except TimeoutError:
            pass
        else:
            raise AssertionError('Timeout was swallowed')
        assert not page.pending
        page.observe_network({'method':'network.beforeRequestSent','params':{'request':{'request':'secret-session-id','url':'https://test.local/api?key=secret','method':'GET'}}})
        page.observe_network({'method':'network.responseCompleted','params':{'request':{'request':'secret-session-id','url':'https://test.local/api?key=secret','method':'GET'},'response':{'status':403}}})
        assert not page.diagnostic_requests
        choices=(main.BrowserChoice('QA one','qa-one.exe'),main.BrowserChoice('QA two','qa-two.exe'))
        manager=main.NativeFirefoxBridgeManager(choices)
        watched=SimpleNamespace(read_call_status=AsyncMock(side_effect=TimeoutError('status deadline')),
                                websocket=SimpleNamespace(closed=False))
        failures=[None,None]
        await manager._poll_browser_status(0,watched,failures)
        watched.read_call_status=AsyncMock(return_value=dict(attention='',finished=False,connected=False,
                                                           start=False,end=False,searching=False))
        await manager._poll_browser_status(0,watched,failures)
        assert failures[0] is None
        stop = asyncio.Event()
        task = asyncio.create_task(watch_runtime(journal, interval=.005, stop=stop))
        await asyncio.sleep(.01)
        time.sleep(.23)
        await asyncio.sleep(.01)
        stop.set()
        await task
    journal.close()
    data = records(journal.path)
    assert any(item['event']=='browser.control_close' and item['close_code']==1006 for item in data)
    assert any(item['event']=='browser.control_command_error' and item['error_type']=='TimeoutError' for item in data)
    assert any(item['event']=='runtime.event_loop_lag' for item in data)
    polls=[item for item in data if item['event']=='browser.status_poll']
    assert len(polls)==2 and polls[0]['error_type']=='TimeoutError' and polls[1]['healthy']
    assert 'secret-session-id' not in journal.path.read_text(encoding='utf-8')
    print('PASS: browser control closure/timeout, passive BiDi HTTP errors and blocked event-loop timing are distinguished; command parameters and request identities are omitted.')


class FakeAudio:
    def __init__(self, fail_start=0):
        self.streams = []
        self.fail_start = fail_start

    def query_hostapis(self):
        return [{'name':'QA'}]

    def query_devices(self):
        return [{'name':f'Virtual {index}', 'hostapi':0, 'max_input_channels':2 if index<2 else 0,
                 'max_output_channels':2 if index>=2 else 0} for index in range(4)]

    def check_input_settings(self, **kwargs):
        assert kwargs['samplerate']==48000

    check_output_settings = check_input_settings

    def make(self, **kwargs):
        parent = self
        class Stream:
            latency = .06
            closed = False
            def start(self):
                if parent.fail_start and parent.streams.index(self)+1==parent.fail_start:
                    raise RuntimeError('device unavailable')
            def abort(self):
                pass
            def close(self):
                self.closed = True
        stream = Stream()
        self.streams.append(stream)
        return stream

    InputStream = OutputStream = make


def audio_config():
    spec = lambda index:dict(name=f'Virtual {index}',hostapi='QA')
    return {'confirm_virtual_devices':True,'filter_notifications':False,'legs':[{'capture':spec(0),'playback':spec(2)},
                                                   {'capture':spec(1),'playback':spec(3)}]}


def test_audio(directory):
    journal = SessionJournal(directory)
    sd = FakeAudio()
    bridge = SystemAudioBridge(audio_config(), journal, sd=sd)
    bridge.start()
    bridge.input_callback(1,np.full((960,2),.25,np.float32),960,None,False)
    bridge.input_callback(0,np.full((960,2),.1,np.float32),960,None,False)
    deadline=time.monotonic()+1
    while not bridge.health()['ticks'] and time.monotonic()<deadline:
        time.sleep(.001)
    first,second=np.zeros((960,2),np.float32),np.zeros((960,2),np.float32)
    bridge.output_callback(0,first,960,None,False)
    bridge.output_callback(1,second,960,None,False)
    assert np.allclose(first,.175,atol=.0001) and np.allclose(second,.07,atol=.0001)
    bridge.feed_discord(1,np.full((960,2),6000,dtype='<i2').tobytes())
    before=bridge.health()['ticks']
    bridge.input_callback(0,np.zeros((960,2),np.float32),960,None,False)
    deadline=time.monotonic()+1
    while bridge.health()['ticks']==before and time.monotonic()<deadline:
        time.sleep(.001)
    bridge.output_callback(0,first,960,None,False)
    bridge.output_callback(1,second,960,None,False)
    assert np.allclose(first,6000*.7/32768,atol=.0001) and np.allclose(first,second,atol=.0001)
    bridge.stop()
    assert all(stream.closed for stream in sd.streams) and not bridge.worker.is_alive()
    broken = FakeAudio(fail_start=3)
    bridge = SystemAudioBridge(audio_config(), journal, sd=broken)
    try:
        bridge.start()
    except RuntimeError:
        pass
    else:
        raise AssertionError('Partial startup succeeded')
    assert all(stream.closed for stream in broken.streams) and not bridge.worker.is_alive()
    config=audio_config()
    config['legs'][1]['playback']=config['legs'][0]['playback']
    try:
        SystemAudioBridge(config,journal,sd=sd)
    except ValueError:
        pass
    else:
        raise AssertionError('Shared microphone was allowed')
    journal.close()
    print('PASS: peers receive the opposite voice without self-echo, Discord PCM reaches both, four explicit endpoints are required, and failed startup closes every stream and worker.')


async def test_experiment(directory):
    from browser_ipc import IPCPage
    workers=[]
    class Worker:
        def __init__(self,journal):
            self.start=AsyncMock()
            self.launch=AsyncMock()
            self.close=AsyncMock()
            workers.append(self)
    journal=SessionJournal(directory)
    stop=asyncio.Event()
    stop.set()
    args=SimpleNamespace(engine='chrome',url='https://example.test/')
    with patch.object(session_compare,'BrowserWorker',Worker),patch.object(IPCPage,'goto',new=AsyncMock()),patch.object(session_compare,'ROOT',Path(directory)):
        await session_compare.run_playwright(args,journal,stop)
        assert IPCPage.goto.await_count==2
    assert len(workers)==1 and workers[0].launch.await_count==2 and workers[0].close.await_count==1
    assert all(not call.kwargs.get('private') for call in workers[0].launch.call_args_list)
    journal.close()
    print('PASS: stock Playwright uses persistent contexts and the installed Chrome channel without stealth, custom headers, page scripts or network overrides; both contexts close.')


async def test_project_audio(directory):
    journal=SessionJournal(directory)
    from collections import deque
    mixer=SimpleNamespace(start=AsyncMock(),close=lambda:None,enabled=[False,False],error='',
                          received=deque(),outputs=[main.SampleQueue(),main.SampleQueue()],
                          last_frame=time.monotonic(),channels=[('QA in 1','QA mic 1'),('QA in 2','QA mic 2')])
    callbacks=[]
    def attach(callback):
        callbacks.append(callback)
        return True
    mixer.set_audio_callback=attach
    with patch.object(main,'IS_LINUX',False),patch.object(main,'SystemMixer',return_value=mixer),patch.object(main,'MatrixMixer',return_value=mixer):
        bridge=ProjectAudioBridge(journal,filter_notifications=False)
    await bridge.start()
    await asyncio.sleep(.01)
    assert callbacks and callbacks[-1] is not None
    mixer.received.append((0,np.full(960,1000,dtype='<i2').tobytes()))
    mixer.received.append((1,np.full(960,2000,dtype='<i2').tobytes()))
    callbacks[-1]()
    assert np.allclose(mixer.outputs[0].take(960),1400/32768,atol=.0001)
    assert np.allclose(mixer.outputs[1].take(960),700/32768,atol=.0001)
    assert bridge.health()['running'] and not bridge.health()['error']
    await bridge.stop()
    assert callbacks[-1] is None and not bridge.running and bridge.task is None
    journal.close()
    print('PASS: the comparison can reuse the existing project driver and exact audio clock/router, returns each peer only the opposite voice and detaches the callback on shutdown.')


async def test_cancel_audio_start(directory):
    started=threading.Event()
    released=threading.Event()
    state=[]
    class SlowAudio:
        error=''
        def start(self):
            started.set()
            assert released.wait(2)
            state.append('started')
        def stop(self):
            state.append('stopped')
    args=SimpleNamespace(url='https://example.test/',audio_config='fixture',no_audio=False,project_audio=False,
                         duration=1,mode='ordinary',engine='chrome')
    with patch.object(session_compare,'ROOT',Path(directory)),patch.object(SystemAudioBridge,'from_file',return_value=SlowAudio()):
        task=asyncio.create_task(session_compare.run(args))
        while not started.is_set():
            await asyncio.sleep(.005)
        task.cancel()
        await asyncio.sleep(.02)
        assert not state and not task.done()
        released.set()
        await asyncio.gather(task,return_exceptions=True)
    assert state==['started','stopped'] and task.cancelled()
    print('PASS: cancellation waits for a slow audio-device startup to finish before closing it; no background startup survives shutdown.')


async def run():
    with tempfile.TemporaryDirectory() as directory:
        test_journal(directory)
        test_raw_and_rotation(directory)
        test_observer(directory)
        await test_browser_runtime(directory)
        test_audio(directory)
        await test_experiment(directory)
        await test_project_audio(directory)
        await test_cancel_audio_start(directory)


if __name__=='__main__':
    asyncio.run(run())
