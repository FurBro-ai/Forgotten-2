import argparse
import asyncio
from bisect import bisect_right
from collections import Counter, defaultdict
import glob
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from browser_ipc import BrowserWorker, IPCPage
from session_diagnostics import SessionJournal


ROOT = Path(__file__).resolve().parent


def client_behavior_analysis(records):
    def stamp(item):
        value = item.get('observed_at_ms')
        return value if isinstance(value,(int,float)) else item.get('monotonic',0)*1000
    requests = sorted((item for item in records if item['event']=='network.request'),key=stamp)
    actions = sorted((item for item in records if item['event']=='client.command_start'),key=stamp)
    previous,duplicate_requests = {},[]
    responses = {(item.get('run'),item.get('source'),item.get('request')):item.get('status')
                 for item in records if item['event']=='network.response' and item.get('request') is not None}
    for item in requests:
        signature = item.get('request_signature')
        key = item.get('run'),item.get('source'),signature or (item.get('method'),item.get('url'))
        earlier = previous.get(key)
        if earlier is not None and not item.get('redirect_hop') and 0<=stamp(item)-stamp(earlier)<=1000:
            duplicate_requests.append(dict(source=item.get('source'),url=item.get('url'),method=item.get('method'),
                gap_ms=round(stamp(item)-stamp(earlier),1),phase=item.get('phase'),request=item.get('request'),
                previous_request=earlier.get('request'),previous_status=responses.get((earlier.get('run'),earlier.get('source'),earlier.get('request'))),
                signature_complete=bool(signature and item.get('signature_complete') and earlier.get('signature_complete')),
                resource=item.get('resource'),interpretation='Повтор за ≤1 с; может быть штатным polling/retry. Не доказан лишний запрос.'))
        previous[key] = item
    previous,duplicate_actions = {},[]
    synchrony = []
    recent = []
    for item in actions:
        key = item.get('run'),item.get('source'),item.get('method'),item.get('target')
        earlier = previous.get(key)
        if earlier is not None and 0<=stamp(item)-stamp(earlier)<=1000 and item.get('effect') in ('page-input','navigation'):
            duplicate_actions.append(dict(source=item.get('source'),method=item.get('method'),target=item.get('target'),
                gap_ms=round(stamp(item)-stamp(earlier),1),operations=[earlier.get('operation'),item.get('operation')]))
        previous[key] = item
        recent = [old for old in recent if stamp(item)-stamp(old)<=250]
        if item.get('effect') in ('page-input','navigation'):
            for old in recent:
                if old.get('run')==item.get('run') and old.get('source')!=item.get('source') and old.get('effect')==item.get('effect'):
                    synchrony.append(dict(sources=[old.get('source'),item.get('source')],method=item.get('method'),
                        gap_ms=round(stamp(item)-stamp(old),1),effect=item.get('effect')))
            recent.append(item)
    correlations = []
    action_index = defaultdict(list)
    for action in actions:
        if action.get('effect') in ('page-input','navigation'):
            action_index[action.get('run'),action.get('source')].append(action)
    action_times = {key:[stamp(action) for action in group] for key,group in action_index.items()}
    for item in requests:
        root_source = re.sub(r'/page-\d+$','',str(item.get('source','')))
        key = item.get('run'),root_source
        position = bisect_right(action_times.get(key,[]),stamp(item))-1
        latest = action_index[key][position] if position>=0 else None
        if latest and stamp(item)-stamp(latest)<=2000:
            correlations.append(dict(url=item.get('url'),method=item.get('method'),phase=item.get('phase'),
                operation=latest.get('operation'),client_method=latest.get('method'),gap_ms=round(stamp(item)-stamp(latest),1)))
    reads = Counter()
    for item in records:
        if item['event']=='client.read_metrics':
            reads.update(item.get('operations',{}))
    return dict(request_count=len(requests),client_commands=len(actions),
        capture_coverage=dict(client_commands=any(item['event'].startswith('client.') for item in records),
                              complete_request_signatures=sum(bool(item.get('request_signature') and item.get('signature_complete')) for item in requests),
                              unknown_or_incomplete_request_signatures=sum(not (item.get('request_signature') and item.get('signature_complete')) for item in requests)),
        repeated_request_count=len(duplicate_requests),repeated_requests=duplicate_requests[:1000],
        repeated_action_count=len(duplicate_actions),repeated_actions=duplicate_actions[:1000],
        cross_session_burst_count=len(synchrony),cross_session_bursts=synchrony[:1000],
        requests_near_client_actions=correlations[:1000],local_read_counts=dict(reads),
        failed_or_unconfirmed_commands=[item for item in records if item['event']=='client.command_end' and item.get('outcome')!='completed'][:1000],
        client_specific_operations=[
            dict(operation='stock Playwright/CDP control',kind='automation',effect='штатное программное управление браузером'),
            dict(operation='status/settings reads',kind='instrumentation',effect='чтение DOM через IPC; само по себе не HTTP-запрос к сайту'),
            dict(operation='virtual microphone selection',kind='audio-configuration',effect='настройка браузера до сайта; сайт получает реальное выбранное аудиоустройство'),
            dict(operation='paired/all-window commands',kind='configured-workflow',effect='включённый парный режим запускает действия нескольких окон через asyncio.gather')],
        limitation='Это инвентаризация автоматизации и эвристики повторов, не модель живого пользователя. Без сопоставимого ручного прогона нельзя объявлять запрос лишним или причиной бана. Одинаковые скрытые URL без полной сигнатуры могут отличаться. Примеры ограничены 1000.')


def captcha_timeline(records):
    grouped = defaultdict(list)
    for item in records:
        if item['event'].startswith('network.') and isinstance(item.get('elapsed_ms'),(int,float)):
            grouped[(item.get('run'),item.get('source'))].append(item)
    sessions = []
    relevant = {'network.request','network.request_extra','network.response','network.response_extra',
                'network.response_content','network.failed','network.websocket_notice','network.websocket_close',
                'network.websocket_error','network.storage_snapshot','network.captcha_confirmation'}
    for (run,source),items in grouped.items():
        items.sort(key=lambda item:item['elapsed_ms'])
        spans = []
        for item in items:
            if item['event']=='network.action' and item.get('action_name')=='navigate':
                spans.append([])
            if not spans:
                spans.append([])
            spans[-1].append(item)
        for index,span in enumerate(spans):
            shown = [item for item in span if item['event']=='network.captcha_shown']
            hidden = [item for item in span if item['event']=='network.captcha_hidden']
            marks = [item for item in span if item['event']=='network.captcha_confirmation']
            bans = [item for item in span if item['event']=='network.ban_observed']
            entry = next((item['elapsed_ms'] for item in span if item['event']=='network.action' and item.get('action_name')=='navigate'),None)
            if entry is None:
                continue
            first = next((item['elapsed_ms'] for item in shown if item.get('episode')==1),None)
            second = next((item['elapsed_ms'] for item in shown if item.get('episode')==2),None)
            first_manual = next((item['elapsed_ms'] for item in marks if item.get('mark')=='captcha-1-shown'),None)
            second_manual = next((item['elapsed_ms'] for item in marks if item.get('mark')=='captcha-2-shown'),None)
            first_evidence = 'visible-DOM' if first is not None else 'operator-report' if first_manual is not None else 'unavailable'
            second_evidence = 'visible-DOM' if second is not None else 'operator-report' if second_manual is not None else 'unavailable'
            first = first if first is not None else first_manual
            second = second if second is not None else second_manual
            first_passed = next((item['elapsed_ms'] for item in marks if item.get('mark')=='captcha-1-passed'),None)
            first_hidden = next((item['elapsed_ms'] for item in hidden if item.get('episode')==1),None)
            ban = bans[0]['elapsed_ms'] if bans else None
            anchors = [point for point in (first_passed,first_hidden) if point is not None]
            anchor = min(anchors) if anchors else None
            stop = second if second is not None else ban if ban is not None else span[-1]['elapsed_ms']
            between = [item for item in span if item['event'] in relevant and anchor is not None and anchor<=item['elapsed_ms']<=stop]
            ban_window = [item for item in span if item['event'] in relevant and ban is not None and
                          ban-5000<=item.get('received_elapsed_ms',item['elapsed_ms'])<=ban+1000]
            transition = [item for item in span if item['event'] in relevant and anchor is not None and
                          anchor-2000<=item.get('received_elapsed_ms',item['elapsed_ms'])<=anchor+2000]
            delta = lambda start,end:round((end-start)/1000,3) if start is not None and end is not None and end>=start else None
            sessions.append(dict(run=run,source=source,navigation_segment=index,
                outcome='ban-observed' if ban is not None else 'ban-not-observed-in-window',
                observed_seconds=delta(entry,span[-1]['elapsed_ms']),
                milestones_ms=dict(entry=entry,first_captcha=first,first_hidden=first_hidden,
                                   first_passed_operator_report=first_passed,second_captcha=second,ban=ban),
                milestone_evidence=dict(first=first_evidence,second=second_evidence,passed='operator-report; not server verification'),
                intervals_seconds=dict(entry_to_first=delta(entry,first),first_to_second=delta(first,second),
                                       first_passed_to_second=delta(first_passed,second),second_to_ban=delta(second,ban),
                                       entry_to_ban=delta(entry,ban)),
                captcha_events=sorted(shown+hidden+marks,key=lambda item:item['elapsed_ms']),
                first_transition_window=dict(events=transition,limitation='Окно ±2 секунды вокруг первого скрытия/метки; время принятия CAPTCHA сервером неизвестно.'),
                between_first_and_second=dict(anchor='operator-reported-pass' if anchor is not None and anchor==first_passed else 'hidden-with-unknown-outcome',
                                              available=anchor is not None and stop>=anchor,events=between),
                ban_window=ban_window,
                ban_response_candidates=[item for item in ban_window if item['event']=='network.response_content' and item.get('blocking_notice')],
                socket_notice_candidates=[item for item in ban_window if item['event']=='network.websocket_notice' and item.get('blocking_notice')],
                limitation='Показ/закрытие виджета не доказывает прохождение. Повторы внутри непрерывно открытой CAPTCHA могут не различаться. Ответы рядом с баном не доказывают причинность.'))
    return sessions


def captcha_comparison(current, previous):
    def overview(records):
        timelines = captcha_timeline(records)
        return dict(outcomes=dict(Counter(item['outcome'] for item in timelines)),
                    intervals=[item['intervals_seconds'] for item in timelines],
                    between_requests=[dict(method=event.get('method'),url=event.get('url'))
                                      for item in timelines for event in item['between_first_and_second']['events'] if event['event']=='network.request'],
                    block_notices=[dict(url=event.get('url'),status=event.get('status'),details=event.get('details'))
                                   for item in timelines for event in item['ban_response_candidates']],
                    storage_observations=[dict(phase=item.get('phase'),trigger=item.get('trigger'),
                                              names=[entry.get('name') for entry in item.get('entries',[])],
                                              total=item.get('total'),truncated=item.get('truncated'))
                                          for item in records if item['event']=='network.storage_snapshot'])
    return dict(current=overview(current),baseline=overview(previous),
                limitation='Сравнение наблюдений, а не доказательство причины. Окно без бана не гарантирует отсутствие блокировки позже. HMAC cookies сравнимы только внутри одного наблюдателя.')


async def operator_marks(worker, session):
    commands = {'1':'captcha-1-passed','2':'captcha-2-passed','a':'captcha-1-shown','b':'captcha-2-shown','f':'captcha-failed'}
    while True:
        key = None
        if sys.platform=='win32':
            import msvcrt
            if msvcrt.kbhit():
                key = msvcrt.getwch().lower()
        else:
            import select
            if select.select([sys.stdin],[],[],0)[0]:
                line = sys.stdin.readline()
                if not line:
                    return
                key = line.strip().lower()
        if key=='q':
            return
        if key in commands:
            await worker.call('diagnostic_mark',dict(session=session,name=commands[key]))
            print(f'Метка оператора: {commands[key]}',flush=True)
        await asyncio.sleep(.1)


def read_logs(paths):
    records, invalid = [], 0
    for path in paths:
        with Path(path).open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    value = json.loads(line)
                    if not isinstance(value,dict) or not isinstance(value.get('event'),str):
                        raise ValueError('Invalid event')
                    records.append(value)
                except (ValueError,TypeError):
                    invalid += 1
    records.sort(key=lambda item:(item.get('time',''),item.get('monotonic',0)))
    return records,invalid


def inventory(records):
    requests, scripts = set(), defaultdict(set)
    for item in records:
        if item['event'] == 'network.request':
            requests.add((item.get('method',''),item.get('url',''),item.get('resource','')))
        if item['event'] == 'network.script' and item.get('url'):
            if item.get('sha256'):
                scripts[item['url']].add(item['sha256'])
            else:
                scripts[item['url']]
    return requests,scripts


def field_inventory(records):
    values = defaultdict(lambda:defaultdict(set))
    requests = defaultdict(set)
    for item in records:
        if item['event']=='network.request':
            requests[item.get('run'),item.get('source'),item.get('transport_request')].add((item.get('method'),item.get('url')))
    for item in records:
        if item['event'] not in ('network.request','network.request_extra'):
            continue
        targets = {(item.get('method'),item.get('url'))} if item['event']=='network.request' else requests.get(
            (item.get('run'),item.get('source'),item.get('transport_request')),set())
        for target in targets:
            for field in item.get('request_fields',[]):
                values[target][field['name']].add(field['value'])
    return {f'{method} {url}':{name:sorted(items) for name,items in sorted(fields.items())}
            for (method,url),fields in sorted(values.items())}


def report(paths, baseline=()):
    data,invalid = read_logs(paths)
    previous,previous_invalid = read_logs(baseline)
    requests,scripts = inventory(data)
    old_requests,old_scripts = inventory(previous)
    current_fields,old_fields = field_inventory(data),field_inventory(previous)
    coverage = [item for item in data if item['event']=='network.coverage']
    old_coverage = [item for item in previous if item['event']=='network.coverage']
    timing = []
    responses,protocols,tls = Counter(),Counter(),Counter()
    markers = set()
    first = {}
    rates = {}
    for item in data:
        if not item['event'].startswith('network.') or not isinstance(item.get('elapsed_ms'),(int,float)):
            continue
        source = f'{item.get("run")}/{item.get("source")}'
        rate = rates.setdefault(source,dict(requests=0,observed_ms=0))
        rate['observed_ms'] = max(rate['observed_ms'],item['elapsed_ms'])
        if item['event']=='network.request':
            rate['requests'] += 1
    for rate in rates.values():
        rate['requests_per_minute'] = round(rate['requests']*60000/rate['observed_ms'],2) if rate['observed_ms'] else None
    for item in data:
        name = item['event']
        if name == 'network.response':
            responses[str(item.get('status'))] += 1
            protocols[str(item.get('protocol'))] += 1
            security = item.get('tls')
            if security:
                tls[(security.get('protocol'),security.get('cipher'))] += 1
            markers.update(item.get('markers',[]))
        if name == 'network.page_state':
            markers.update(item.get('markers',[]))
            active_challenge = any(marker in item.get('markers',[]) for marker in
                                   ('verification-title','visible-challenge-frame','visible-captcha-container'))
            for kind,detected in [('ban',item.get('ban')),('challenge',active_challenge)]:
                if detected:
                    key = item.get('run'),item.get('source'),kind
                    first.setdefault(key,{key:value for key,value in item.items() if key in
                        ('run','source','time','elapsed_ms','since_navigation_ms','action','since_action_ms','markers')})
                    first[key]['kind'] = kind
        if name in ('network.action','network.page_state','network.websocket_close','network.websocket_error','network.failed'):
            timing.append(item)
    dropped = sum(item.get('journal_dropped',0) for item in data)
    losses = [item for item in data if item['event'] in ('network.tracking_loss','network.observer_error')]
    baseline_complete = bool(old_coverage) and not previous_invalid and not any(
        item.get('journal_dropped') or item['event'] in ('network.tracking_loss','network.observer_error') for item in previous)
    return {
        'files':[str(Path(path).resolve()) for path in paths],
        'baseline_files':[str(Path(path).resolve()) for path in baseline],
        'event_count':len(data),'invalid_lines':invalid,'journal_dropped':dropped,
        'coverage':coverage,'observer_gaps':losses,
        'comparison':{'available':bool(previous),'detailed_baseline_present':bool(old_coverage),
                      'baseline_has_no_reported_gaps':baseline_complete,
                      'limitation':'Разница наблюдений не доказывает обновление сайта: действия, кеш и длительность должны совпадать.',
                      'baseline_invalid_lines':previous_invalid,
                      'requests_observed_only_in_current':sorted(requests-old_requests) if old_coverage else [],
                      'requests_observed_only_in_baseline':sorted(old_requests-requests) if old_coverage else [],
                      'scripts_observed_only_in_current':sorted(scripts.keys()-old_scripts.keys()) if old_coverage else [],
                      'request_field_differences':[dict(endpoint=endpoint,before=old_fields[endpoint],after=current_fields[endpoint])
                                                   for endpoint in sorted(current_fields.keys() & old_fields.keys())
                                                   if current_fields[endpoint] != old_fields[endpoint]],
                      'changed_script_content':[{'url':url,'before':sorted(old_scripts[url]),'after':sorted(scripts[url])}
                                                for url in sorted(scripts.keys() & old_scripts.keys())
                                                if old_scripts[url] and scripts[url] and old_scripts[url] != scripts[url]]},
        'request_inventory':sorted(requests),'script_inventory':{url:sorted(values) for url,values in sorted(scripts.items())},
        'request_field_inventory':current_fields,'request_rates':rates,
        'field_association_limit':'ExtraInfo связан по transport_request; при редиректах ID переиспользуется, поэтому поля объединяются для цепочки и не доказывают точный hop.',
        'response_statuses':dict(responses),'http_protocols':dict(protocols),
        'tls_negotiation':[dict(protocol=key[0],cipher=key[1],responses=count) for key,count in tls.items()],
        'tls_fingerprint':{'available':False,'reason':'CDP не предоставляет полный ClientHello. Согласованные TLS/cipher не являются JA3/JA4. Внешние fingerprint-сервисы не вызывались.'},
        'verification_markers':sorted(markers),
        'interpretation':'Cloudflare edge — признак инфраструктуры, не доказательство challenge. Собственная защита не определяется по отсутствию известных маркеров.',
        'first_detections':list(first.values()),'timeline':timing,
        'captcha_timeline':captcha_timeline(data),'captcha_comparison':captcha_comparison(data,previous),
        'client_behavior':client_behavior_analysis(data),
        'client_behavior_baseline':client_behavior_analysis(previous) if previous else None,
        'timing_limit':'Обнаружение DOM опрашивается раз в секунду; фоновая вкладка/нагрузка могут задержать проверку. Метка показывает момент наблюдения, не решение сервера.',
        'conclusion':'Причина блокировки не установлена. Эти журналы фиксируют наблюдения и не раскрывают внутренние правила сервера.'}


def expand(values):
    return sorted({path for value in values for path in glob.glob(value) if Path(path).is_file()})


async def capture(args):
    parsed = urlsplit(args.url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Укажите HTTP/HTTPS URL без учётных данных.')
    if not 1 <= args.duration <= 86400:
        raise ValueError('Продолжительность: от 1 до 86400 секунд.')
    daily = args.duration > 1800
    journal = SessionJournal(args.output,mode='network-daily' if daily else 'network',
        **(dict(capacity=8192,max_bytes=16_000_000,backup_count=127) if daily else {}))
    worker = BrowserWorker(journal)
    marks = None
    try:
        await worker.start()
        await worker.launch('network-test',profile=args.profile,headless=args.headless,diagnostics=True)
        page = IPCPage(worker,'network-test')
        print(f'Журнал: {journal.path}',flush=True)
        print('Только наблюдение: поиск, разговоры и повторные подключения автоматически не запускаются.',flush=True)
        await page.goto(args.url)
        if sys.stdin.isatty() and not args.headless:
            print('После успешной CAPTCHA: 1 — первая, 2 — вторая. A/B — вручную отметить появление первой/второй; F — не пройдена; Q — завершить. Это метки, не действия на сайте.',flush=True)
            marks = asyncio.create_task(operator_marks(worker,'network-test'))
        deadline = asyncio.get_running_loop().time()+args.duration
        while asyncio.get_running_loop().time()<deadline and not page.websocket.closed and not (marks and marks.done()):
            await asyncio.sleep(.25)
    except asyncio.CancelledError:
        journal.emit('experiment.cancelled')
        raise
    except Exception as exc:
        journal.exception('experiment.error',exc)
        raise
    finally:
        if marks:
            marks.cancel()
            await asyncio.gather(marks,return_exceptions=True)
        await worker.close()
        await asyncio.to_thread(journal.close)
        paths = expand([str(journal.path)+'*'])
        if daily:
            from daily_diagnostics import scan, compare
            current = scan([Path(path) for path in paths])
            previous_paths = expand(args.baseline)
            previous = scan([Path(path) for path in previous_paths]) if previous_paths else None
            result = dict(current=current,baseline=previous,comparison=compare(current,previous))
        else:
            result = report(paths,expand(args.baseline))
        destination = journal.path.with_suffix('.report.json')
        destination.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'Отчёт: {destination}',flush=True)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command',required=True)
    collect = commands.add_parser('capture')
    collect.add_argument('--url',required=True)
    collect.add_argument('--duration',type=float,default=120)
    collect.add_argument('--profile',type=Path,default=ROOT/'.tools'/'session-lab-profiles'/'network-chrome')
    collect.add_argument('--output',type=Path,default=ROOT/'logs'/'sessions')
    collect.add_argument('--headless',action='store_true')
    collect.add_argument('--baseline',nargs='*',default=[])
    compare = commands.add_parser('report')
    compare.add_argument('files',nargs='+')
    compare.add_argument('--baseline',nargs='*',default=[])
    args = parser.parse_args()
    if args.command == 'capture':
        asyncio.run(capture(args))
    else:
        paths = expand(args.files)
        if not paths:
            parser.error('Журналы не найдены.')
        print(json.dumps(report(paths,expand(args.baseline)),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Диагностика завершена.')
