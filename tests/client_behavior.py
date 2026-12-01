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
from network_diagnostics import client_behavior_analysis, report
from session_diagnostics import SessionJournal


def analysis_guards():
    def event(kind,stamp,source='one',**fields):
        return dict(event=kind,observed_at_ms=stamp,source=source,run='qa',**fields)
    records = [event('network.request',100,source='one/page-1',method='POST',url='http://local/test',request=1,
                     request_signature='same',signature_complete=True),
               event('network.request',400,source='one/page-1',method='POST',url='http://local/test',request=2,
                     request_signature='same',signature_complete=True),
               event('network.request',500,source='one/page-1',method='POST',url='http://local/test',request=3,
                     request_signature='different-query-or-content',signature_complete=True),
               event('network.request',600,source='one/page-1',method='POST',url='http://local/test',request=4,
                     request_signature='same',signature_complete=True,redirect_hop=True),
               event('client.command_start',1000,method='locator',target='a',operation=10,effect='page-input'),
               event('client.command_start',1150,method='locator',target='a',operation=11,effect='page-input'),
               event('client.command_start',1200,source='two',method='locator',target='a',operation=12,effect='page-input'),
               event('client.command_end',1300,operation=11,outcome='failed-or-unconfirmed')]
    value = client_behavior_analysis(records)
    assert value['repeated_request_count']==1
    assert value['repeated_action_count']==1 and value['cross_session_burst_count']==2
    assert len(value['failed_or_unconfirmed_commands'])==1
    print('PASS: changed query/content signatures and redirect hops cannot be reported as proven duplicate requests; repeated inputs, cross-session bursts and failed acknowledgements remain distinct.')


async def browser_fixture(directory):
    received = []
    async def index(request):
        return web.Response(text='''<!doctype html><button id="probe" onclick="fetch('/probe',{method:'POST',body:'PRIVATE_REQUEST'})">Local probe</button>''',content_type='text/html')
    async def probe(request):
        received.append(await request.text())
        return web.json_response(dict(ok=True))
    app = web.Application()
    app.router.add_get('/',index)
    app.router.add_post('/probe',probe)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner,'127.0.0.1',0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    journal = SessionJournal(directory,mode='client-behavior-fixture')
    worker = BrowserWorker(journal)
    def forbidden(*args,**kwargs):
        raise AssertionError('Python attempted an outbound connection')
    profiles = tempfile.TemporaryDirectory()
    try:
        with patch.object(socket.socket,'connect',forbidden),patch.object(socket.socket,'connect_ex',forbidden):
            await worker.start()
            for source in ('one','two'):
                await worker.launch(source,profile=Path(profiles.name)/source,headless=True,diagnostics=True)
                await IPCPage(worker,source).goto(origin)
            first,second = IPCPage(worker,'one'),IPCPage(worker,'two')
            for _ in range(3):
                await first.read_call_status()
            await first.locator('#probe').click()
            await first.locator('#probe').click()
            await asyncio.gather(first.locator('#probe').click(),second.locator('#probe').click())
            for _ in range(100):
                if len(received)==4:
                    break
                await asyncio.sleep(.02)
            assert len(received)==4
    finally:
        await worker.close()
        journal.close()
        profiles.cleanup()
        await runner.cleanup()
    text = journal.path.read_text(encoding='utf-8')
    assert 'PRIVATE_REQUEST' not in text
    value = report([journal.path])
    behavior = value['client_behavior']
    assert behavior['local_read_counts']['snapshot']==3
    assert behavior['repeated_action_count']>=1 and behavior['cross_session_burst_count']>=1
    assert behavior['repeated_request_count']>=1
    assert any(item['signature_complete'] for item in behavior['repeated_requests'])
    assert len([item for item in value['request_inventory'] if item[0]=='POST'])==1
    value['fixture_notice']='Local two-window browser fixture only; scripted clicks were confined to localhost.'
    path = Path(directory)/'client-behavior.report.json'
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'PASS: real Chrome logs exactly four fixture POSTs for four requested clicks, aggregates three local reads without extra site requests, correlates control commands and network activity, and preserves secret-free signatures. Report: {path}')


if __name__=='__main__':
    analysis_guards()
    if '--output' in sys.argv:
        output = Path(sys.argv[sys.argv.index('--output')+1]).resolve()
        output.mkdir(parents=True,exist_ok=True)
        asyncio.run(browser_fixture(output))
    else:
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(browser_fixture(directory))
