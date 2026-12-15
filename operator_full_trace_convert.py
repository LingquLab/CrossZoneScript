"""Convert retained full-operator marks into named Perfetto/Chrome timelines.

Keep every raw event, pair repeated internal phases by core, and normalize each
rank on the requested local or calibrated common timebase. Conversion reads local files only and performs no checksum.
"""
import argparse
from collections import defaultdict
from decimal import Decimal
import math
import json
from pathlib import Path
import re

NAMES = {int(k): v for k, v in json.loads(Path(__file__).with_name('operator_full_trace_stages.json').read_text()).items()}
IDS = {v: k for k, v in NAMES.items()}
NOTE = ('Full operator, 32 senders +24 receivers. Rank clocks have independent origins. '
        'Instants preserve all exported marks; slices measure Scalar issue boundaries and include trace overhead. '
        'MTE2/MTE3/Vector work can overlap; an issue-end mark is not DMA completion. '
        'CQ tracks preserve actual poll begin and completion observation; observed latency is an upper bound. '
        'New per-core CQ builds omit relay_gate and keep the independent round barrier outside the timed operator; '
        'older producers may include relay_gate and round synchronization in full_round. '
        'Detailed marks are enabled on configured rounds; earlier-failure snapshots may be partial. '
        'No device run or checksum is performed by this converter.')


def label(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()


PAIRS = [(IDS[name], IDS[name[:-5]+'End'], label(name[:-5]))
         for name in IDS if name != 'Begin' and name.endswith('Begin') and name[:-5]+'End' in IDS]
PAIRS += [(IDS[a], IDS[b], name) for a, b, name in (
    ('Begin','End','source_operator_head'), ('Begin','RoundEnd','full_round'),
    ('Begin','InputReady','input'), ('InputReady','SelectionReady','selection'),
    ('SelectionReady','OrdinalsReady','ordinals'), ('OrdinalsReady','ControlReady','control_build'),
    ('ControlReady','ControlPublished','control_publish'),
    ('RelayBegin','RelayBitmapReady','relay_bitmap_wait'),
    ('RelayBegin','RelayAllIssued','relay_until_all_issued'),
    ('RelayTargetsBegin','RelayTargetsIssued','relay_targets_issue'),
    ('RelayTargetsIssued','RelayTargetsReady','relay_targets_until_ready'),
    ('CountPublishBegin','CountPublishIssued','count_publish_issue'))]


def convert_rank(path, rank, metadata=None, core_tracks_only=False, mixed_roles=False):
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not rows:
        return [], {'rank': rank, 'cores': 0, 'events': 0, 'partial': True}
    origin = min(row['tick'] for row in rows)
    rate = 0
    if metadata is not None:
        model = metadata['model']
        if (metadata['schema'] != 'ubx-full-clock-v1' or metadata['rank'] != rank or
                metadata['clock_revision'] != '3c7195b5fc8bc1584fcb05f891bc32d07e359dff' or
                model['rank'] != rank or model['state'] != 2 or model['samples'] < 4 or
                model['frequency'] != 1000000000 or model['window_us'] != 20000000 or
                model['span'] < 20000000000 or not model['generation'] or
                not math.isfinite(model['offset']) or not math.isfinite(model['rate']) or abs(model['rate']) >= .001 or
                {row['round'] for row in rows} != {metadata['round']}):
            raise ValueError('invalid clock binding/model/trace round')
        origin = metadata['clock_target']
        rate = Decimal(str(model['rate']))
    def timestamp(tick):
        if metadata is None:
            return (tick-origin)/1000
        return float((Decimal(tick-origin)+Decimal(str(model['offset']))+
                      rate*Decimal(tick-model['anchor']))/1000)
    def duration(first, last):
        return float(Decimal(last-first)*(1+rate)/1000)
    timebase = 'rank0 calibrated timebase' if metadata is not None else 'independent origin'
    events = [dict(ph='M', name='process_name', pid=rank, tid=0,
                   args={'name': f'rank {rank} / {timebase}'})]
    by_core = defaultdict(list)
    for raw in rows:
        row = dict(raw, stage=raw['meta'] & 0xffff,
                   aux=(raw['meta'] >> 16) & 0xffff, amount=raw['meta'] >> 32)
        by_core[row['core']].append(row)
    complete = True
    for core, points in sorted(by_core.items()):
        points.sort(key=lambda p: p['index'])
        role = 'RECEIVER' if core >= 32 else ('RDMA' if core % 8 >= 4 else 'URMA')
        name = f'receiver {core-32:02d}' if core >= 32 else f'group {core//8} / {role}'
        if mixed_roles and core < 32:
            name += ' / receiver '+str(24+(core//8)*2+core%8-6) if core%8 >= 6 else ' / relay '+str((core//8)*6+core%8)
        events.append(dict(ph='M', name='thread_name', pid=rank, tid=core,
                           args={'name': f'core {core:02d} / {name}'}))
        events.append(dict(ph='M', name='thread_sort_index', pid=rank, tid=core, args={'sort_index': core}))
        common = dict(rank=rank, core=core, role=role)
        def span(name, first, last, track=core, **args):
            if last['tick'] < first['tick']:
                raise ValueError('negative trace interval')
            events.append(dict(ph='X', name=name, cat=role, pid=rank, tid=track,
                ts=timestamp(first['tick']), dur=duration(first['tick'],last['tick']),
                args=dict(common, begin_aux=first['aux'], begin_amount=first['amount'],
                          end_aux=last['aux'], end_amount=last['amount'], **args)))
        for point in points:
            events.append(dict(ph='i', s='t', name=label(NAMES.get(point['stage'], f"stage_{point['stage']}")),
                cat=role, pid=rank, tid=core, ts=timestamp(point['tick']),
                args=dict(common, round=point['round'], index=point['index'], stage=point['stage'],
                          aux=point['aux'], amount=point['amount'], raw_tick=point['tick'], raw_meta=point['meta'])))
        for begin, end, name in PAIRS:
            if core >= 32 and name == 'source_operator_head':
                continue
            pending = None
            for point in points:
                if point['stage'] == begin:
                    pending = point
                elif point['stage'] == end and pending is not None:
                    span(name, pending, point);pending = None
        if core < 32:
            starts, cq_start = {}, {}
            for point in points:
                slot = point['aux']
                if point['stage'] == 11:
                    starts[slot] = point
                elif point['stage'] == 18:
                    cq_start[slot] = point
                elif point['stage'] in (19, 20, 21) and slot in starts:
                    track = core if core_tracks_only else 128+core*2+slot % 2
                    if not core_tracks_only:
                        events.append(dict(ph='M', name='thread_name', pid=rank, tid=track,
                                           args={'name': f'core {core:02d} / slot {slot} CQ'}))
                    transfer_us = duration(starts[slot]['tick'],point['tick'])
                    success = point['stage'] == 19
                    span('transfer_until_cq' if success else label(NAMES[point['stage']]), starts[slot], point,
                         track=track, slot=slot, completed=success,
                         observed_GBps=starts[slot]['amount']/transfer_us/1000 if success and transfer_us else None)
                    if slot in cq_start:
                        span('cq_poll', cq_start[slot], point, track=track, slot=slot)
        complete &= points[-1]['stage'] == IDS['RoundEnd']
    return events, {'rank': rank, 'cores': len(by_core), 'events': len(rows),
                    'partial': len(by_core) != 56 or not complete}


def write_trace(path, events, clock_metadata=None, core_tracks_only=False, mixed_roles=False):
    note = NOTE
    if clock_metadata is not None:
        note = NOTE.replace('Rank clocks have independent origins.',
                            'All ranks use frozen calibration models and the common rank0 target; model error remains.')
        models = clock_metadata if isinstance(clock_metadata,list) else [clock_metadata]
        if all(m.get('profile_mode') == 'core-total' for m in models):
            note = ('Core entry/exit only, after own CQ and DMA drain; independent round barrier excluded. '
                    'Frozen calibration models map all ranks to the common rank0 timebase; model error remains. '
                    'No internal stages, queue performance marks, device rerun or checksum.')
    if core_tracks_only:
        note=note.replace('CQ tracks preserve', 'CQ events on owning core tracks preserve')
        assert all(0 <= e['tid'] < 56 for e in events), 'unexpected non-core track'
    if mixed_roles:
        note=note.replace('32 senders +24 receivers.', '56 physical cores: 32 senders, 24 relay workers and 32 receiver workers including RDMA helpers.')
    path.write_text(json.dumps(dict(traceEvents=events, displayTimeUnit='us', otherData={'note': note, 'clock_models':clock_metadata}),
                              ensure_ascii=False, separators=(',', ':'))+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser();parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    receiver_quiet_us=args.get('receiver_quiet_us',0);assert receiver_quiet_us in (0,10,20)
    bs=args.get('bs',512);assert bs in (32,64,128,256,512)
    core_tracks_only=args.get('core_tracks_only',False);mixed_roles=args.get('mixed_roles',False)
    assert isinstance(core_tracks_only,bool) and isinstance(mixed_roles,bool)
    directory = Path(args['directory']);merged, ranks = [], []
    clock_metadata = None
    if args.get('clock_aligned',False):
        clock_metadata = [json.loads((directory/f'rank{rank}.jsonl.clock.json').read_text(encoding='utf-8'))
                          for rank in range(16)]
        assert all(m.get('bs',512)==bs and m.get('receiver_quiet_us',0)==receiver_quiet_us for m in clock_metadata), 'clock metadata BS/quiet mismatch'
        assert len({(m['round'],m['clock_target']) for m in clock_metadata}) == 1, 'trace attempts/targets differ'
    for rank in range(16):
        source = directory/f'rank{rank}.jsonl.trace.jsonl'
        if not source.is_file():
            if clock_metadata is not None:
                raise ValueError(f'missing calibrated trace rank{rank}')
            ranks.append({'rank': rank, 'cores': 0, 'events': 0, 'partial': True});continue
        events, info = convert_rank(source, rank, clock_metadata[rank] if clock_metadata else None,core_tracks_only,mixed_roles)
        write_trace(directory/f'rank{rank}.trace.json', events, clock_metadata[rank] if clock_metadata else None,core_tracks_only,mixed_roles);merged.extend(events);ranks.append(info)
    assert merged, 'no retained trace marks to convert'
    output = directory/f'operator-full-bs{bs}.trace.json';write_trace(output, merged, clock_metadata,core_tracks_only,mixed_roles)
    (directory/'README.txt').write_text(f'Open operator-full-bs{bs}.trace.json in Perfetto.\n'+('Calibrated rank0 timebase. ' if clock_metadata else '')+json.loads(output.read_text(encoding='utf-8'))['otherData']['note']+'\n'+
        json.dumps(ranks, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'converted': True, 'timeline': str(output), 'ranks': ranks,
                      'clock_aligned': clock_metadata is not None, 'core_tracks_only':core_tracks_only, 'mixed_roles':mixed_roles, 'device_run': False, 'checksum': 'not requested'}, separators=(',', ':')))


if __name__ == '__main__':
    main()
