import argparse
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
import glob
import heapq
import json
import math
from pathlib import Path
import sys


def timestamp(record):
    try:
        return datetime.fromisoformat(record['time'].replace('Z', '+00:00')).timestamp()
    except (KeyError, TypeError, ValueError, OverflowError):
        value = record.get('observed_at_ms')
        return value / 1000 if isinstance(value, (int, float)) and math.isfinite(value) else None


def expand(values):
    paths = set()
    for value in values:
        for path in glob.glob(str(value)):
            file = Path(path)
            if file.is_file() and (file.name.endswith('.jsonl') or '.jsonl.' in file.name and file.suffix[1:].isdigit()):
                paths.add(file.resolve())
    return sorted(paths)


def merged_records(paths, quality):
    def read(path):
        previous = -float('inf')
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict) or not isinstance(record.get('event'), str):
                        raise ValueError()
                    when = timestamp(record)
                    if when is None:
                        raise ValueError()
                except (ValueError, TypeError, OverflowError):
                    quality['invalid_lines'] += 1
                    continue
                if when < previous:
                    quality['clock_regressions'] += 1
                previous = when
                yield when, record
    yield from heapq.merge(*(read(path) for path in paths),
                          key=lambda pair:(pair[0],str(pair[1].get('run','')),pair[1].get('sequence',0)))


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='milliseconds') if value is not None else None


def bounded_put(mapping, key, value, quality):
    if key not in mapping and len(mapping) >= 50000:
        mapping.pop(next(iter(mapping)))
        quality['analysis_key_evictions'] += 1
    mapping[key] = value


def scan(paths, day=None, utc_offset=3):
    quality = Counter()
    offset = timezone(timedelta(hours=utc_offset))
    first = last = None
    events, totals, reads = Counter(), Counter(), Counter()
    hours, minutes = defaultdict(Counter), defaultdict(Counter)
    sources, endpoints, scripts = Counter(), Counter(), Counter()
    previous_requests, previous_inputs, previous_sockets = {}, {}, {}
    recent_inputs, recent_patterns = deque(), deque()
    sequence = {}
    runs = {}
    coverage = []
    examples = defaultdict(list)
    bans = []
    last_call = {}
    repeating = {}
    heartbeats = {}
    first_ban = None
    threshold_note = 'Диагностические окна: повтор ≤1 с, межоконная команда ≤250 мс, повтор WebSocket ≤60 с, короткий разговор ≤5 с. Это не пороги защиты сайта.'

    def count(name, when, amount=1):
        totals[name] += amount
        local = datetime.fromtimestamp(when, offset)
        hours[local.strftime('%Y-%m-%dT%H:00%z')][name] += amount
        minutes[int(when // 60)][name] += amount

    def pattern(kind, when, record, **details):
        count(kind, when)
        example = dict(kind=kind, time=utc(when), run=record.get('run'),source=record.get('source'), **details)
        if len(examples[kind]) < 50:
            examples[kind].append(example)
        recent_patterns.append((when, example))
        while recent_patterns and (when - recent_patterns[0][0] > 3600 or len(recent_patterns) > 10000):
            if len(recent_patterns) > 10000 and when-recent_patterns[0][0] <= 3600:
                quality['pattern_example_evictions'] += 1
            recent_patterns.popleft()

    for when, item in merged_records(paths, quality):
        run = str(item.get('run', 'unknown'))
        if day and datetime.fromtimestamp(when, offset).date().isoformat() != day:
            continue
        if run not in runs and len(runs) >= 4096:
            raise ValueError('Слишком много запусков в одном отчёте; выберите один день.')
        state = runs.setdefault(run, dict(start_seen=False, end_seen=False, network_seen=False))
        seq = item.get('sequence')
        if isinstance(seq, int):
            old = sequence.get(run)
            if old is not None and seq > old + 1:
                quality['missing_sequences'] += seq-old-1
            if old is not None and seq <= old:
                quality['reordered_or_duplicate_sequences'] += 1
            sequence[run] = max(old or 0, seq)
        quality['journal_dropped'] += int(item.get('journal_dropped', 0))
        quality['history_lost_records'] += bool(item.get('journal_history_lost'))
        name = item['event']
        source = str(item.get('source', 'unknown'))
        if first is None:
            first = when
        last = max(last or when, when)
        if last-first > 3*86400:
            raise ValueError('Выберите один день через --date/--baseline-date; предел отчёта — 72 часа.')
        events[name] += 1
        count('events', when)
        if name.startswith('network.'):
            state['network_seen'] = True
        if name == 'session.start':
            state['start_seen'] = True
        elif name == 'session.end':
            state['end_seen'] = True
        elif name == 'client.session_start':
            count('browser_session_starts',when)
        elif name == 'network.coverage':
            if len(coverage) < 128:
                coverage.append(item)
            count('observer_attached', when)
        elif name in ('network.observer_error', 'network.tracking_loss'):
            count('observer_gaps', when)
            quality['observer_gaps'] += 1
        elif name == 'network.heartbeat':
            count('observer_heartbeats', when)
            key = run,source
            old = heartbeats.get(key)
            if old is not None and when-old > 90:
                quality['observer_silences'] += 1
                pattern('observer_silences',when,item,seconds=round(when-old,3))
            bounded_put(heartbeats,key,when,quality)
        elif name == 'network.request':
            count('requests', when)
            sources[source] += 1
            endpoint = (str(item.get('method', '?')), str(item.get('url', '?')), str(item.get('resource', '?')))
            if endpoint not in endpoints and len(endpoints) >= 10000:
                endpoint = ('[other]', '[other]', '[other]')
                quality['endpoint_overflow'] += 1
            endpoints[endpoint] += 1
            signature = item.get('request_signature')
            complete = bool(signature and item.get('signature_complete'))
            count('complete_request_signatures' if complete else 'incomplete_request_signatures', when)
            key = (run, source, signature or endpoint)
            old = previous_requests.get(key)
            stats = repeating.get(key)
            if stats is None:
                stats = dict(source=source,endpoint=endpoint,count=0,interval_count=0,mean=0.,m2=0.,minimum=None,maximum=None,
                             complete=complete)
                bounded_put(repeating,key,stats,quality)
            stats['count'] += 1
            stats['complete'] = stats['complete'] and complete
            if old is not None and when >= old[0] and not item.get('redirect_hop'):
                gap = when-old[0]
                stats['interval_count'] += 1
                delta = gap-stats['mean']
                stats['mean'] += delta/stats['interval_count']
                stats['m2'] += delta*(gap-stats['mean'])
                stats['minimum'] = gap if stats['minimum'] is None else min(gap,stats['minimum'])
                stats['maximum'] = gap if stats['maximum'] is None else max(gap,stats['maximum'])
            if old is not None and not item.get('redirect_hop') and 0 <= when-old[0] <= 1:
                pattern('rapid_repeated_requests', when, item, gap_ms=round((when-old[0])*1000, 1),
                        endpoint=endpoint, exact_content_signature=complete and old[1])
            bounded_put(previous_requests, key, (when, complete), quality)
        elif name == 'network.response':
            count('responses', when)
            count(f'http_{item.get("status", "unknown")}', when)
            if item.get('redirect'):
                count('redirects', when)
        elif name == 'network.finished':
            duration = item.get('duration_ms')
            if isinstance(duration, (int, float)):
                count('request_duration_samples', when)
                count('request_duration_ms_sum', when, duration)
                if duration >= 5000:
                    pattern('slow_requests', when, item, duration_ms=duration, url=item.get('url'))
        elif name == 'network.failed':
            pattern('failed_requests', when, item, error=item.get('error'), canceled=item.get('canceled'))
        elif name == 'network.script':
            key = (str(item.get('url')), str(item.get('sha256')))
            if len(scripts) < 10000 or key in scripts:
                scripts[key] += 1
        elif name == 'client.read_metrics':
            reads.update(item.get('operations', {}))
        elif name == 'client.site_action':
            count(f'site_action_{item.get("action")}', when)
        elif name == 'client.command_start':
            count('client_commands', when)
            effect = item.get('effect')
            if effect == 'browser-audio-setting':
                count('audio_setting_commands',when)
            elif effect == 'local-log-mark':
                count('local_log_marks',when)
            if effect in ('page-input', 'navigation'):
                count('page_inputs' if effect == 'page-input' else 'navigations', when)
                key = (run, source, item.get('method'), item.get('target'))
                old = previous_inputs.get(key)
                if old is not None and 0 <= when-old <= 1:
                    pattern('rapid_repeated_commands', when, item, gap_ms=round((when-old)*1000,1), method=item.get('method'))
                bounded_put(previous_inputs, key, when, quality)
                while recent_inputs and when-recent_inputs[0][0] > .25:
                    recent_inputs.popleft()
                if any(other_run == run and other != source for _,other_run,other in recent_inputs):
                    pattern('cross_window_commands', when, item, method=item.get('method'))
                recent_inputs.append((when,run,source))
                if len(recent_inputs) > 10000:
                    recent_inputs.popleft()
                    quality['recent_action_overflow'] += 1
            if item.get('method') == 'reload':
                pattern('reloads', when, item)
        elif name == 'client.command_end' and item.get('outcome') != 'completed':
            pattern('unconfirmed_commands', when, item, method=item.get('method'), error_type=item.get('error_type'))
        elif name == 'network.websocket_open':
            count('websocket_opens', when)
            key = (run,source,item.get('url'))
            old = previous_sockets.get(key)
            if old is not None and 0 <= when-old <= 60:
                pattern('rapid_socket_reopens', when, item, gap_seconds=round(when-old,3), url=item.get('url'))
            bounded_put(previous_sockets,key,when,quality)
        elif name in ('network.websocket_close','network.websocket_error'):
            count(name.removeprefix('network.'), when)
            if name.endswith('close'):
                count(f'ws_close_{item.get("close_code", "unknown")}',when)
        elif name == 'network.websocket_metrics':
            for key, value in item.get('frames_by_direction_opcode', {}).items():
                count(f'ws_frames_{key}', when, value.get('frames',0))
                count(f'ws_bytes_{key}', when, value.get('bytes',0))
        elif name == 'network.page_state':
            key = (run,source)
            old = last_call.get(key)
            connected = bool(item.get('connected'))
            if old is not None and old[0] and not connected:
                count('call_ends_observed',when)
                if 0 <= when-old[1] <= 5:
                    pattern('short_call_observations',when,item,duration_seconds=round(when-old[1],3))
            if connected and (old is None or not old[0]):
                count('call_starts_observed',when)
            bounded_put(last_call,key,(connected,old[1] if old and old[0] and connected else when),quality)
        elif name == 'runtime.log' and item.get('close_code') is not None:
            count(f'discord_close_{item["close_code"]}',when)
        if name in ('network.captcha_shown','network.captcha_hidden','network.ban_observed'):
            count(name.removeprefix('network.'),when)
        if name == 'network.ban_observed' and len(bans) < 100:
            first_ban = when if first_ban is None else min(first_ban,when)
            candidates = [example for point,example in recent_patterns if 0 <= when-point <= 3600 and str(example.get('run','unknown')) == run]
            bans.append(dict(time=utc(when),source=source,observed_at=when,
                first_pattern_in_previous_hour=candidates[0] if candidates else None,
                seconds_from_first_pattern=round(when-next(point for point,example in recent_patterns if 0 <= when-point <= 3600 and str(example.get('run','unknown')) == run),3) if candidates else None,
                patterns_in_previous_hour=len(candidates),recent_examples=candidates[-100:]))

    duration = last-first if first is not None else 0
    if not totals:
        quality['no_records'] += 1
    quality['runs_without_start'] = sum(not item['start_seen'] for item in runs.values())
    quality['runs_without_end'] = sum(not item['end_seen'] for item in runs.values())
    quality['runs_without_network'] = sum(not item['network_seen'] for item in runs.values())
    if not coverage:
        quality['no_network_coverage'] += 1

    def window(start, end):
        result = Counter()
        if start is not None:
            for minute, counts in minutes.items():
                if start <= minute*60 < end:
                    result.update(counts)
        return dict(result)

    for ban in bans:
        point = ban.pop('observed_at')
        ban['previous_60_minutes'] = window(point-3600,point)
        ban['previous_10_minutes'] = window(point-600,point)
        ban['note'] = 'Окна по минутным корзинам; совпадение по времени не доказывает причину. Примеры могут относиться к другому окну клиента.'
    start_minute = math.floor(first/60)*60 if first is not None else None
    end_minute = (math.floor(last/60)+1)*60 if last is not None else None
    if first_ban is not None:
        end_minute = (math.floor(first_ban/60)+1)*60
    width = min(3600, max(60, (duration//120)*60)) if first is not None else 0
    beginning = window(start_minute, start_minute+width) if first is not None else {}
    ending = window(end_minute-width,end_minute) if first is not None else {}
    fatal = ('invalid_lines','clock_regressions','journal_dropped','history_lost_records','missing_sequences',
             'reordered_or_duplicate_sequences','analysis_key_evictions','observer_gaps','observer_silences',
             'pattern_example_evictions','no_network_coverage','runs_without_network','no_records')
    repeated_groups = []
    for stats in sorted(repeating.values(),key=lambda item:item['count'],reverse=True)[:100]:
        if stats['count'] < 5:
            continue
        repeated_groups.append(dict(source=stats['source'],endpoint=stats['endpoint'],count=stats['count'],
            exact_content_signature=stats['complete'],interval_samples=stats['interval_count'],
            mean_interval_seconds=round(stats['mean'],3),min_interval_seconds=stats['minimum'],max_interval_seconds=stats['maximum'],
            coefficient_of_variation=round(math.sqrt(max(0,stats['m2'])/stats['interval_count'])/stats['mean'],3)
                if stats['interval_count'] and stats['mean'] else None))
    cumulative = Counter()
    hourly = []
    for hour,counts in sorted(hours.items()):
        cumulative.update(counts)
        hourly.append(dict(hour=hour,counts=dict(counts),cumulative=dict(cumulative)))
    return dict(files=[str(path) for path in paths], date_filter=day, utc_offset=utc_offset,
        first_event=utc(first),last_event=utc(last),observed_span_seconds=round(duration,3),
        outcome='ban-observed' if bans else 'ban-not-observed-in-window',
        quality=dict(quality),no_reported_gaps=not any(quality[key] for key in fatal),coverage=coverage,
        totals=dict(totals),event_counts=dict(events),source_request_counts=dict(sources),local_read_counts=dict(reads),
        hourly=hourly,frequent_request_groups=repeated_groups,
        endpoint_counts=[dict(method=key[0],url=key[1],resource=key[2],count=value) for key,value in endpoints.most_common()],
        script_counts=[dict(url=key[0],sha256=key[1],count=value) for key,value in scripts.most_common()],
        rates_per_hour={key:round(value*3600/duration,3) for key,value in totals.items() if key != 'events'} if duration else {},
        beginning_vs_end=dict(window_seconds=width,end_anchor='first-observed-ban' if first_ban is not None else 'last-event',
            minute_buckets=True,beginning=beginning,end=ending,
            delta={key:ending.get(key,0)-beginning.get(key,0) for key in beginning.keys()|ending.keys()}),
        pattern_examples=dict(examples),bans=bans,threshold_note=threshold_note,
        client_specific_operations=[
            dict(operation='stock Playwright/CDP',effect='штатное управление и пассивное наблюдение браузера; не скрывается'),
            dict(operation='DOM/IPC reads',effect='чтение статуса и настроек, не отдельный HTTP-запрос к сайту',counts=dict(reads)),
            dict(operation='page input/navigation',effect='команды скрипта; ручные клики этим журналом не перехватываются',
                 count=totals['page_inputs']+totals['navigations']),
            dict(operation='paired/all-window actions',effect='возможные команды нескольких окон; сравнение с ручным эталоном не выполнено',
                 observed_cross_window_commands=totals['cross_window_commands'])],
        limitations=['Нет доказанной причины бана и нет эталона поведения человека.',
            'Сигнатуры сравниваются только внутри одного наблюдателя; разные тела/параметры могут скрываться за одним URL.',
            'WebSocket ping/pong видны только когда CDP отдаёт соответствующие кадры; TCP/HTTP2 keepalive здесь не виден.',
            'Охват ограничен подключёнными вкладками; service worker и отдельные iframe могут быть неполными.',
            'Тела запросов, аудио, переписка и значения cookies не сохраняются. Детали ответов ограничены очищенными диагностическими полями.',
            'Отсутствие бана в выбранном окне не означает, что день завершился без ограничений.'])


def compare(current, baseline):
    if baseline is None:
        return dict(available=False,reason='Нужен сопоставимый журнал дня без наблюдаемого бана.')
    keys = current['totals'].keys() | baseline['totals'].keys()
    endpoints = lambda report:{(item['method'],item['url'],item['resource']):item['count'] for item in report['endpoint_counts']}
    before, after = endpoints(baseline),endpoints(current)
    script_map = lambda report:{(item['url'],item['sha256']) for item in report['script_counts']}
    old_scripts,new_scripts=script_map(baseline),script_map(current)
    return dict(available=True,clean_baseline=baseline['outcome']=='ban-not-observed-in-window',
        both_have_no_reported_gaps=current['no_reported_gaps'] and baseline['no_reported_gaps'],
        span_seconds=dict(current=current['observed_span_seconds'],baseline=baseline['observed_span_seconds']),
        counts=[dict(metric=key,current=current['totals'].get(key,0),baseline=baseline['totals'].get(key,0),
                     current_per_hour=current['rates_per_hour'].get(key),baseline_per_hour=baseline['rates_per_hour'].get(key)) for key in sorted(keys)],
        endpoints=[dict(method=key[0],url=key[1],resource=key[2],current=after.get(key,0),baseline=before.get(key,0))
                   for key in sorted(before.keys() | after.keys())],
        scripts_observed_only_in_current=[dict(url=url,sha256=digest) for url,digest in sorted(new_scripts-old_scripts)],
        scripts_observed_only_in_baseline=[dict(url=url,sha256=digest) for url,digest in sorted(old_scripts-new_scripts)],
        note='Частоты нормализованы по наблюдаемому интервалу, включая простои. Сравните число окон, действия и полноту захвата; ручной эталон не подменяется этим сравнением.')


def main():
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    parser = argparse.ArgumentParser()
    parser.add_argument('--current',nargs='+',required=True)
    parser.add_argument('--baseline',nargs='*',default=[])
    parser.add_argument('--date')
    parser.add_argument('--baseline-date')
    parser.add_argument('--utc-offset',type=float,default=3)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if not math.isfinite(args.utc_offset) or not -23 <= args.utc_offset <= 23:
        parser.error('Смещение UTC должно быть от -23 до 23 часов.')
    for day in (args.date,args.baseline_date):
        if day:
            datetime.strptime(day,'%Y-%m-%d')
    current, baseline = expand(args.current),expand(args.baseline)
    if not current or args.baseline and not baseline:
        parser.error('Не найдены исходные JSONL-журналы; отчёты JSON не являются журналами.')
    result = scan(current,args.date,args.utc_offset)
    previous = scan(baseline,args.baseline_date,args.utc_offset) if baseline else None
    value = dict(current=result,baseline=previous,comparison=compare(result,previous),
                 conclusion='Причина блокировки не установлена; отчёт показывает наблюдения, динамику и пробелы данных.')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Отчёт: {args.output.resolve()}')
    print(f'Интервал: {result["observed_span_seconds"]} с. Запросов: {result["totals"].get("requests",0)}. Бан: {result["outcome"]}.')
    print('Причина бана не установлена. Полнота данных: '+json.dumps(result['quality'],ensure_ascii=False))


if __name__ == '__main__':
    main()
