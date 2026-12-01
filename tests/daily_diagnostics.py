import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from daily_diagnostics import scan, compare, expand
from session_diagnostics import SessionJournal
from browser_ipc import runtime_paths


def day_fixture(directory, blocked):
    start = datetime(2026,10,19,21,tzinfo=timezone.utc)
    records = []
    def add(seconds,event,**fields):
        records.append(dict(time=(start+timedelta(seconds=seconds)).isoformat(timespec='milliseconds'),
                            run='blocked' if blocked else 'baseline',event=event,**dict({'source':'one/page-1'},**fields)))
    add(0,'session.start')
    add(.01,'network.coverage',passive=True,scope='fixture')
    for second in range(30,86400,30):
        add(second,'network.heartbeat')
    for second in range(1,86400,60):
        add(second,'network.request',request=second,request_signature='fixed-query-and-content',signature_complete=True,
            method='GET',url='https://fixture.test/poll',resource='Fetch')
        add(second+.01,'network.response',request=second,status=200)
    if blocked:
        for second in range(82800,86400,60):
            add(second,'network.request',request=second,request_signature='burst',signature_complete=True,
                method='POST',url='https://fixture.test/action',resource='XHR')
            add(second+.1,'network.request',request=second+1,request_signature='burst',signature_complete=True,
                method='POST',url='https://fixture.test/action',resource='XHR')
            add(second+.2,'client.command_start',method='locator',target='site-control',effect='page-input',source='one')
            add(second+.25,'client.command_start',method='locator',target='site-control',effect='page-input',source='two')
            add(second+.3,'client.command_start',method='locator',target='site-control',effect='page-input',source='one')
        add(86000,'network.websocket_open',url='wss://fixture.test/ws')
        add(86002,'network.websocket_open',url='wss://fixture.test/ws')
        add(86010,'network.websocket_metrics',frames_by_direction_opcode={'sent_9':dict(frames=10,bytes=20)})
        add(86200,'network.ban_observed')
    add(86399,'session.end')
    records.sort(key=lambda item:item['time'])
    for index,record in enumerate(records):
        record['sequence']=index+1
    base = Path(directory)/('blocked.jsonl' if blocked else 'baseline.jsonl')
    midpoint = len(records)//2
    base.with_suffix('.jsonl.1').write_text('\n'.join(json.dumps(record) for record in records[:midpoint])+'\n',encoding='utf-8')
    base.write_text('\n'.join(json.dumps(record) for record in records[midpoint:])+'\n',encoding='utf-8')
    return expand([str(base)+'*'])


def test_day(directory):
    blocked_files, baseline_files = day_fixture(directory,True),day_fixture(directory,False)
    current, baseline = scan(blocked_files,'2026-10-20'),scan(baseline_files,'2026-10-20')
    assert current['no_reported_gaps'] and baseline['no_reported_gaps']
    assert current['observed_span_seconds']==86399 and len(current['hourly'])==24
    assert current['totals']['rapid_repeated_requests']==60
    assert current['totals']['rapid_repeated_commands']==60
    assert current['totals']['cross_window_commands']==120
    assert current['totals']['rapid_socket_reopens']==1 and current['totals']['ws_frames_sent_9']==10
    assert current['hourly'][-1]['cumulative']['requests']==current['totals']['requests']
    assert current['beginning_vs_end']['delta']['requests'] > 0
    assert current['beginning_vs_end']['end_anchor']=='first-observed-ban'
    assert current['bans'][0]['seconds_from_first_pattern']==3399.9
    assert current['bans'][0]['previous_10_minutes']['rapid_repeated_requests'] > 0
    assert current['frequent_request_groups'][0]['count']==1440
    assert current['frequent_request_groups'][0]['mean_interval_seconds']==60
    result = compare(current,baseline)
    assert result['available'] and result['clean_baseline'] and result['both_have_no_reported_gaps']
    metric = next(row for row in result['counts'] if row['metric']=='requests')
    assert metric['current']-metric['baseline']==120
    assert not compare(current,None)['available']
    assert not scan(blocked_files,'2026-10-21')['no_reported_gaps']
    output=Path(directory)/'report.json'
    command=[sys.executable,str(Path(__file__).resolve().parents[1]/'daily_diagnostics.py'),
             '--current',str(Path(directory)/'blocked.jsonl*'),'--baseline',str(Path(directory)/'baseline.jsonl*'),
             '--date','2026-10-20','--baseline-date','2026-10-20','--output',str(output)]
    process=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert process.returncode==0,process.stderr
    assert json.loads(output.read_text(encoding='utf-8'))['comparison']['both_have_no_reported_gaps']
    assert expand([str(output)])==[]
    print('PASS: two synthetic 24-hour days compare hourly/cumulative/rates, repeated requests, synchronous commands, WebSocket reopens/pings, pre-ban lead times and end-of-day growth; rotation order and local date filters stay correct.')


def test_quality(directory):
    path=Path(directory)/'gaps.jsonl'
    records=[dict(time='2026-10-20T00:00:00Z',event='session.start',run='one',sequence=1),
             dict(time='2026-10-20T00:00:01Z',event='network.coverage',run='one',sequence=3),
             dict(time='2026-10-20T00:00:02Z',event='network.request',run='one',sequence=4,
                  method='GET',url='https://fixture.test/same',request_signature='a',signature_complete=True),
             dict(time='2026-10-20T00:00:02.100Z',event='network.request',run='one',sequence=5,
                  method='GET',url='https://fixture.test/same',request_signature='b',signature_complete=True),
             dict(time='2026-10-20T00:00:02.200Z',event='network.request',run='one',sequence=6,
                  method='GET',url='https://fixture.test/same',request_signature='a',signature_complete=True,redirect_hop=True),
             dict(time='2026-10-20T00:00:03Z',event='network.heartbeat',source='page',run='one',sequence=7),
             dict(time='2026-10-20T00:03:03Z',event='network.heartbeat',source='page',run='one',sequence=8,journal_history_lost=True)]
    path.write_text('\n'.join(json.dumps(record) for record in records)+'\ninvalid\n',encoding='utf-8')
    result=scan([path])
    assert result['quality']['missing_sequences']==1 and result['quality']['invalid_lines']==1
    assert result['quality']['history_lost_records']==1 and result['quality']['observer_silences']==1
    assert not result['no_reported_gaps'] and not result['totals'].get('rapid_repeated_requests')
    assert not scan([path],'2026-10-21')['no_reported_gaps']
    print('PASS: missing/corrupt/evicted records and observer stalls stay visible; changed-content requests and redirects do not become exact duplicate evidence.')


def test_rotation(directory):
    journal=SessionJournal(directory,mode='retention-fixture',max_bytes=1200,backup_count=2,capacity=4096)
    for number in range(100):
        journal.emit('data',number=number)
    journal.close()
    paths=expand([str(journal.path)+'*'])
    assert len(paths)==3
    result=scan(paths)
    assert result['quality']['history_lost_records'] and not result['no_reported_gaps']
    assert not journal.worker.is_alive()
    print('PASS: bounded retention flags erased history instead of silently reporting a complete day; writer closes cleanly.')


def test_socket_metadata():
    node,_=runtime_paths()
    script=r'''
const {NetworkDiagnostics,diagnosticContent}=require('./browser_network_diagnostics.cjs');
const events=[],handlers={};
const cdp={on:(name,fn)=>handlers[name]=fn,send:async()=>({}),detach:async()=>{}};
const page={context:()=>({newCDPSession:async()=>cdp,browser:()=>({version:()=> 'fixture'})}),once:()=>{},isClosed:()=>true};
(async()=>{
const d=new NetworkDiagnostics(page,'fixture',(event,source,fields)=>events.push({event,source,...fields}));
await d.start();
handlers['Network.webSocketCreated']({requestId:'ws',url:'wss://fixture.test/ws?secret=PRIVATE'});
for(let i=0;i<10;i++)handlers['Network.webSocketFrameSent']({requestId:'ws',response:{opcode:9,payloadData:Buffer.from('ping').toString('base64')}});
handlers['Network.webSocketFrameReceived']({requestId:'ws',response:{opcode:1,payloadData:'{"message":"blocked PRIVATE_CHAT"}'}});
handlers['Network.webSocketClosed']({requestId:'ws'});
await d.close();
console.log(JSON.stringify(events));
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
    completed=subprocess.run([str(node),'-'],input=script,text=True,encoding='utf-8',capture_output=True,cwd=Path(__file__).resolve().parents[1],timeout=20)
    assert completed.returncode==0,completed.stderr
    assert 'PRIVATE' not in completed.stdout and 'PRIVATE_CHAT' not in completed.stdout
    events=json.loads(completed.stdout)
    metric=next(item for item in events if item['event']=='network.websocket_metrics')
    assert metric['frames_by_direction_opcode']['sent_9']['frames']==10
    assert metric['frames_by_direction_opcode']['sent_9']['bytes']==40
    assert not metric['content_recorded']
    print('PASS: socket direction/opcode/frame/byte metadata is flushed at close; chat and URL secrets never enter the journal.')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as directory:
        test_day(directory)
        test_quality(directory)
        test_rotation(directory)
        test_socket_metadata()
