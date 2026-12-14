"""Convert retained full-operator marks into named Perfetto/Chrome timelines.

Keep every raw event, pair repeated internal phases by core, and normalize each
rank independently. Conversion reads local files only and performs no checksum.
"""
import argparse
from collections import defaultdict
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re

NAMES = {int(k): v for k, v in json.loads(Path(__file__).with_name('operator_full_trace_stages.json').read_text()).items()}
IDS = {v: k for k, v in NAMES.items()}
NOTE = ('Full operator, BS512, 32 senders +24 receivers. Rank clocks have independent origins. '
        'Instants preserve all exported marks; slices measure Scalar issue boundaries and include trace overhead. '
        'MTE2/MTE3/Vector work can overlap; an issue-end mark is not DMA completion. '
        'Each core polls its own CQ after issuing its own tasks; observed latency is an upper bound. '
        'CQ arrows stay on their submitting core. core_total ends on local-sync entry; '
        'rank_total ends on the last local-sync return. DeviceBarrier is excluded. '
        'Detailed marks are enabled on configured rounds; earlier-failure snapshots may be partial. '
        'No device run or checksum is performed by this converter.')


def label(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()


PAIRS = [(IDS[name], IDS[name[:-5]+'End'], label(name[:-5]))
         for name in IDS if name not in ('Begin','CqPollBegin') and name.endswith('Begin') and name[:-5]+'End' in IDS]
PAIRS += [(IDS[a], IDS[b], name) for a, b, name in (
    ('Begin','End','source_operator_head'), ('Begin','LocalSyncBegin','core_total'),
    ('Begin','InputReady','input'), ('InputReady','SelectionReady','selection_13pct'),
    ('SelectionReady','OrdinalsReady','ordinals'), ('OrdinalsReady','ControlReady','control_build'),
    ('ControlReady','ControlPublished','control_publish'),
    ('RelayBegin','RelayBitmapReady','relay_bitmap_wait'),
    ('RelayBegin','RelayAllIssued','relay_until_all_issued'),
    ('RelayTargetsBegin','RelayTargetsIssued','relay_targets_issue'),
    ('RelayTargetsIssued','RelayTargetsReady','relay_targets_until_ready'),
    ('CountPublishBegin','CountPublishIssued','count_publish_issue'))]


def convert_rank(path, rank, urma_only=False, clock_model=None, clock_target=None, round_record=None):
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not rows:
        return [], {'rank': rank, 'cores': 0, 'events': 0, 'partial': True}
    origin = min(row['tick'] for row in rows)
    def position(tick):
        if clock_model is None:
            return (tick-origin)/1000
        with localcontext() as context:
            context.prec = 40
            value = Decimal(tick)
            corrected = value+Decimal(str(clock_model['offset']))+Decimal(str(clock_model['rate']))*(value-clock_model['anchor'])
            return float((corrected-clock_target)/1000)
    clock_name = 'common calibrated target' if clock_model else 'independent origin'
    events = [dict(ph='M', name='process_name', pid=rank, tid=0,
                   args={'name': f'rank {rank} / {clock_name}'})]
    by_core = defaultdict(list)
    for raw in rows:
        row = dict(raw, stage=raw['meta'] & 0xffff,
                   aux=(raw['meta'] >> 16) & 0xffff, amount=raw['meta'] >> 32)
        by_core[row['core']].append(row)
    complete = True
    senders = 16 if urma_only else 32
    total_cores = senders + 24
    pairs = [(a, b, name) for a, b, name in PAIRS
             if not urma_only or name not in ('selection_13pct', 'ordinals')]
    if urma_only:
        pairs.append((IDS['InputReady'], IDS['OrdinalsReady'], 'ordinals'))
    for core, points in sorted(by_core.items()):
        points.sort(key=lambda p: p['index'])
        role = 'RECEIVER' if core >= senders else ('URMA' if urma_only or core % 8 < 4 else 'RDMA')
        name = f'receiver {core-senders:02d}' if core >= senders else f'group {core//(4 if urma_only else 8)} / {role}'
        events.append(dict(ph='M', name='thread_name', pid=rank, tid=core,
                           args={'name': f'core {core:02d} / {name}'}))
        events.append(dict(ph='M', name='thread_sort_index', pid=rank, tid=core, args={'sort_index': core}))
        common = dict(rank=rank, core=core, role=role)
        def span(name, first, last, track=core, **args):
            if last['tick'] < first['tick']:
                raise ValueError('negative trace interval')
            events.append(dict(ph='X', name=name, cat=role, pid=rank, tid=track,
                ts=position(first['tick']), dur=position(last['tick'])-position(first['tick']),
                args=dict(common, begin_aux=first['aux'], begin_amount=first['amount'],
                          end_aux=last['aux'], end_amount=last['amount'], **args)))
        for point in points:
            events.append(dict(ph='i', s='t', name=label(NAMES.get(point['stage'], f"stage_{point['stage']}")),
                cat=role, pid=rank, tid=core, ts=position(point['tick']),
                args=dict(common, round=point['round'], index=point['index'], stage=point['stage'],
                          aux=point['aux'], amount=point['amount'], raw_tick=point['tick'], raw_meta=point['meta'])))
        for begin, end, name in pairs:
            if core >= senders and name == 'source_operator_head':
                continue
            pending = None
            for point in points:
                if point['stage'] == begin:
                    pending = point
                elif point['stage'] == end and pending is not None:
                    span(name, pending, point);pending = None
        if not any(point['stage'] == IDS['LocalSyncBegin'] for point in points):
            first = next((point for point in points if point['stage'] == IDS['Begin']), None)
            if first is not None and points[-1]['stage'] == IDS['RoundEnd']:
                span('full_round_legacy',first,points[-1])
        if core < senders:
            starts, cq_start = {}, {}
            for point in points:
                slot = point['aux']
                if point['stage'] == 11:
                    starts[slot] = point
                elif point['stage'] == 18:
                    cq_start[slot] = point
                elif point['stage'] in (19, 20, 21) and slot in starts:
                    first = starts.pop(slot)
                    if point['tick'] < first['tick']:
                        raise ValueError('negative CQ flow interval')
                    success = point['stage'] == 19
                    flow_id = f"{rank}:{point['round']}:{core}:{slot}:{first['index']}"
                    flow = dict(name='cq_completion',cat=role,pid=rank,tid=core,id=flow_id,
                                args=dict(common,slot=slot,completed=success))
                    events.append(dict(flow,ph='s',ts=position(first['tick'])))
                    events.append(dict(flow,ph='f',bp='e',ts=position(point['tick'])))
                elif point['stage'] == 22 and slot in cq_start:
                    span('cq_poll',cq_start.pop(slot),point,slot=slot)
        complete &= points[-1]['stage'] == IDS['RoundEnd']
    if round_record is not None:
        cores = round_record['cores']
        begin = min(core['begin'] for core in cores)
        end = max(core['local_sync_end'] for core in cores)
        barrier = round_record['barrier']
        if (len(cores) != total_cores or {core['core'] for core in cores} != set(range(total_cores))
                or min(core['local_sync_end'] for core in cores) < max(core['end'] for core in cores)
                or not 0 < begin <= end <= barrier[0] <= barrier[1]
                or (begin,end) != (round_record['rank_begin'],round_record['rank_end'])):
            raise ValueError('invalid rank/local sync/barrier metadata')
        for record in cores:
            points = by_core[record['core']]
            marks = {point['stage']:point['tick'] for point in points}
            if (not 0 < record['begin'] <= record['end'] <= record['local_sync_end']
                    or any(point['round'] != round_record['round'] for point in points)
                    or marks.get(IDS['Begin']) != record['begin']
                    or marks.get(IDS['LocalSyncBegin']) != record['end']
                    or marks.get(IDS['LocalSyncEnd']) != record['local_sync_end']):
                raise ValueError('trace and core timing metadata differ')
        for track,name,first,last in ((total_cores,'DeviceBarrier',barrier[0],barrier[1]),
                                       (total_cores+1,'rank_total',begin,end)):
            events.append(dict(ph='M',name='thread_name',pid=rank,tid=track,args={'name':name}))
            events.append(dict(ph='M',name='thread_sort_index',pid=rank,tid=track,args={'sort_index':track}))
            events.append(dict(ph='X',name=name,cat='RANK',pid=rank,tid=track,
                ts=position(first),dur=position(last)-position(first),
                args=dict(rank=rank,round=round_record['round'],included_in_rank_time=name=='rank_total')))
        events.append(dict(ph='i',s='t',name='rank_complete',pid=rank,tid=total_cores+1,ts=position(end)))
    return events, {'rank': rank, 'cores': len(by_core), 'events': len(rows),
                    'partial': len(by_core) != total_cores or not complete}


def write_trace(path, events, note=NOTE):
    path.write_text(json.dumps(dict(traceEvents=events, displayTimeUnit='us', otherData={'note': note}),
                              ensure_ascii=False, separators=(',', ':'))+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser();parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    urma_only = args.get('urma_only', False)
    assert isinstance(urma_only, bool)
    note = NOTE.replace('32 senders +24 receivers', '16 URMA senders +24 receivers') if urma_only else NOTE
    models = args.get('clock_models')
    target = args.get('clock_target')
    if models:
        assert set(models) == {str(rank) for rank in range(16)} and isinstance(target, int) and target > 0
        assert all(model['rank'] == int(rank) and model['state'] == 2 and model['frequency'] == 1000000000
                   for rank, model in models.items())
        note = note.replace('Rank clocks have independent origins.',
                            'Rank clocks use frozen affine models relative to one common target; physical clock accuracy is not independently measured.')
        note = note.replace('CQ polling starts after rank-local last MEM relay instruction issuance;',
                            'Each core polls its own CQ after issuing its own tasks;')
    directory = Path(args['directory']);merged, ranks = [], []
    for rank in range(16):
        source = directory/f'rank{rank}.jsonl.trace.jsonl'
        if not source.is_file():
            ranks.append({'rank': rank, 'cores': 0, 'events': 0, 'partial': True});continue
        events, info = convert_rank(source, rank, urma_only, models[str(rank)] if models else None, target,
                                   args.get('round_records',{}).get(str(rank)))
        write_trace(directory/f'rank{rank}.trace.json', events, note);merged.extend(events);ranks.append(info)
    assert merged, 'no retained trace marks to convert'
    output = directory/'operator-full-bs512.trace.json';write_trace(output, merged, note)
    (directory/'README.txt').write_text('Open operator-full-bs512.trace.json in Perfetto.\n'+note+'\n'+
        json.dumps(ranks, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'converted': True, 'timeline': str(output), 'ranks': ranks,
                      'device_run': False, 'checksum': 'not requested'}, separators=(',', ':')))


if __name__ == '__main__':
    main()
