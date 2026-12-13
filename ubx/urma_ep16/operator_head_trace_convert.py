"""Decode retained operator-head tick/meta records into named Chrome trace events.

Read green-local JSONL files and retain every measured point alongside phase spans.
Rank clocks are normalized independently; no device run or checksum is performed.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path

STAGES = {
    1: 'begin', 2: 'input_ready', 3: 'selection_ready', 4: 'ordinals_ready',
    5: 'control_ready', 6: 'control_published', 7: 'tasks_ready',
    8: 'encode_begin', 9: 'encode_end', 10: 'sq_published',
    11: 'doorbell_begin', 12: 'doorbell_end', 13: 'end',
    14: 'queue_prefetch_begin', 15: 'queue_prefetch_issued',
    16: 'queue_prefetch_wait_begin', 17: 'queue_prefetch_ready',
    18: 'cq_poll_begin', 19: 'cq_observed', 20: 'cq_timeout', 21: 'cq_error', 22: 'cq_poll_end',
    32: 'histogram_begin', 33: 'histogram_end', 34: 'prefix_begin',
    35: 'prefix_end', 36: 'stable_begin', 37: 'stable_end',
}
PHASES = (
    ('input', 1, 2), ('selection_13pct', 2, 3), ('ordinals', 3, 4),
    ('control_build', 4, 5), ('control_publish', 5, 6),
    ('queue_prefetch', 14, 15), ('queue_prefetch_wait', 16, 17),
    ('histogram', 32, 33), ('prefix', 34, 35), ('stable_order', 36, 37),
)
NOTE = ('Last attempted round (full planning marks on the configured final round; '
        'CQ/doorbell timestamps retained on earlier failure). Times in microseconds from each rank\'s first '
        'recorded point; rank clocks are not aligned across devices. Phase boundaries '
        'measure scalar issue times and include trace overhead. Async completion '
        'stalls belong to the following synchronization; head ends at the last doorbell. '
        'CQ is polled in the same kernel after that core submits both queues. '
        'Observed completion latency is an upper bound; timeout/error has no bandwidth.')


def convert_rank(path, rank):
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    origin = min(row['tick'] for row in rows)
    events = [dict(ph='M', name='process_name', pid=rank, tid=0,
                   args={'name': f'rank {rank} (rank-local origin)'})]
    by_core = defaultdict(list)
    for row in rows:
        row['stage'] = row['meta'] & 0xffff
        row['queue'] = (row['meta'] >> 16) & 0xffff
        row['amount'] = row['meta'] >> 32
        by_core[row['core']].append(row)

    for core, points in sorted(by_core.items()):
        points.sort(key=lambda row: row['index'])
        transport = 'RDMA' if core % 8 >= 4 else 'URMA'
        common = dict(rank=rank, core=core, group=core // 8, transport=transport)
        events.append(dict(ph='M', name='thread_name', pid=rank, tid=core,
                           args={'name': f'core {core:02d} / group {core // 8} / {transport}'}))
        events.append(dict(ph='M', name='thread_sort_index', pid=rank, tid=core,
                           args={'sort_index': core}))

        def span(name, begin, end, track=None, **extra):
            events.append(dict(ph='X', name=name, cat=transport, pid=rank, tid=core if track is None else track,
                               ts=(begin['tick']-origin)/1000,
                               dur=(end['tick']-begin['tick'])/1000,
                               args=dict(common, **extra)))

        first = {}
        for point in points:
            first.setdefault(point['stage'], point)
            # Preserve all raw marks as named instants, including batch/queue IDs.
            events.append(dict(ph='i', s='t', name=STAGES.get(point['stage'], f"stage_{point['stage']}"),
                               cat=transport, pid=rank, tid=core, ts=(point['tick']-origin)/1000,
                               args=dict(common, round=point['round'], index=point['index'],
                                         stage=point['stage'], queue=point['queue'], amount=point['amount'],
                                         raw_tick=point['tick'], raw_meta=point['meta'])))
        if 1 in first and 13 in first:
            span('operator_head', first[1], first[13])
        for name, begin, end in PHASES:
            if begin in first and end in first:
                span(name, first[begin], first[end])

        cursor = first.get(17, first.get(6))
        queue_ready = {}
        encode = {}
        encoded = {}
        published = {}
        doorbell = {}
        db_points = {}
        cq_starts = {}
        prepared = set()
        for point in points:
            stage, queue = point['stage'], point['queue']
            if stage == 7:
                if cursor is not None:
                    span('tasks_compact', cursor, point, queue=queue, requests=point['amount'])
                queue_ready[queue] = point
                cursor = point
            elif stage == 8:
                if queue not in prepared:
                    span('queue_prepare', queue_ready[queue], point, queue=queue)
                    prepared.add(queue)
                elif queue in published:
                    span('next_batch_setup', published[queue], point, queue=queue)
                encode[queue] = point
            elif stage == 9:
                span('wqe_sgl_encode', encode.pop(queue), point, queue=queue, batch=point['amount'])
                encoded[queue] = point
            elif stage == 10:
                span('sq_publish', encoded.pop(queue), point, queue=queue, batch=point['amount'])
                published[queue] = point
            elif stage == 11:
                if queue not in prepared and queue in queue_ready:
                    span('queue_prepare', queue_ready[queue], point, queue=queue)
                elif queue in published:
                    span('queue_state_publish', published[queue], point, queue=queue)
                doorbell[queue] = point
                db_points[queue] = point
            elif stage == 12:
                span('doorbell', doorbell.pop(queue), point, queue=queue)
                cursor = point
            elif stage == 13 and cursor is not None:
                span('head_finish', cursor, point)
            elif stage == 18:
                cq_starts[queue] = point
            elif stage in (19, 20, 21) and queue in db_points:
                track = 128+core*2+queue % 2
                events.append(dict(ph='M', name='thread_name', pid=rank, tid=track,
                                   args={'name': f'core {core:02d} / slot {queue} / {transport} CQ'}))
                begin = db_points[queue]
                elapsed = (point['tick']-begin['tick'])/1000
                fields = dict(queue=queue, bytes=begin['amount'], status=point['amount'],
                              completed=stage == 19, observed_us=elapsed,
                              GBps=begin['amount']/elapsed/1000 if stage == 19 and elapsed else None)
                span('transfer_until_cq' if stage == 19 else STAGES[stage], begin, point, track=track, **fields)
                if queue in cq_starts:
                    span('cq_poll', cq_starts[queue], point, track=track, queue=queue)
    return events


def write_trace(path, events):
    payload = dict(traceEvents=events, displayTimeUnit='us', otherData={'note': NOTE})
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':'))+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text())
    directory = Path(args['directory'])
    merged = []
    for rank in range(16):
        events = convert_rank(directory/f'rank{rank}.jsonl.trace.jsonl', rank)
        write_trace(directory/f'rank{rank}.trace.json', events)
        merged.extend(events)
    output = directory/'operator-head-bs512.trace.json'
    write_trace(output, merged)
    (directory/'README.txt').write_text(
        'Open operator-head-bs512.trace.json in Perfetto or Chrome tracing.\n'
        'rank0.trace.json through rank15.trace.json show individual ranks.\n'
        'Named instant events retain every raw mark; duration slices show measured phases.\n'
        +NOTE+'\nRaw *.jsonl.trace.jsonl files remain unchanged.\n', encoding='utf-8')
    print(json.dumps({'converted': True, 'timeline': str(output),
                      'individual': str(directory/'rankN.trace.json'),
                      'device_run': False, 'checksum': 'not requested'}))


if __name__ == '__main__':
    main()
