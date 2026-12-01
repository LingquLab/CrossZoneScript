"""Decode sparse timings for queue operations on four rank 10 send AIVs."""
import struct
from collections import defaultdict


def summarize_queue_probe(case):
    rank, blocks = 10, 48
    rows = json.loads((case/'export-layout.json').read_text())['ranks']
    row = next(item for item in rows if item['rank'] == rank)
    region = dict(row['exports']['profile'])
    region['addr'] -= row['sys_va_base_addr']
    image, _, _ = decode_sparse_profile(case/'bin', rank, region, blocks)
    pointers = struct.unpack_from('<8I7Q', image)[8:13]
    base = pointers[0] - 128
    times, events, counts = (pointer - base for pointer in pointers[:3])
    origin = min(struct.unpack_from('<Q', image, times + aiv * PROFILE_CAPACITY * 8)[0]
                 for aiv in range(blocks))
    operations = ('CounterRead', 'CounterWrite', 'CqeRead', 'TailUpdate', 'PublishSo', 'ProgressSq')
    event_base = (15 << 28) | (1 << 27)
    def us(cycles):
        return round(cycles / 1650, 3)

    result = {}
    for aiv in (8, 11, 12, 13):
        count, = struct.unpack_from('<I', image, counts + aiv * PROFILE_STATE_STRIDE * 4)
        first = aiv * PROFILE_CAPACITY
        ids = struct.unpack_from(f'<{count}I', image, events + first * 4)
        timestamps = struct.unpack_from(f'<{count}Q', image, times + first * 8)
        pending, starts = defaultdict(list), defaultdict(list)
        slow, scopes = [], []
        drain_batches, drain_completions = [], []
        for cycle, event in sorted(zip(timestamps, ids)):
            if event & event_base != event_base:
                continue
            subtype, payload = divmod(event ^ event_base, 1 << 22)
            if subtype == 23:
                pending[payload].append(cycle)
            elif subtype == 24:
                start = pending[payload].pop(0)
                stage, operation = payload >> 15, payload & 7
                peer, qp = (payload >> 9) & 63, (payload >> 3) & 63
                slow.append([us(cycle - start), operations[operation], stage, peer, qp, us(start - origin)])
            elif subtype == 26:
                starts[payload].append(cycle)
            elif subtype == 27:
                stage, polls = divmod(payload, 1 << 18)
                start = starts[stage].pop(0)
                scopes.append([stage, us(start - origin), us(cycle - start), polls])
            elif subtype == 28:
                drain_batches.append([us(cycle - origin), payload])
            elif subtype == 22 and starts[4]:
                drain_completions.append(us(cycle - origin))
        assert scopes and not any(pending.values()) and not any(starts.values()), aiv
        result[aiv] = dict(drain=scopes[-1], notify=sorted(scopes[:-1], key=lambda item: item[2], reverse=True)[:5],
                           longest_operations=sorted(slow, reverse=True)[:12], slow_operation_count=len(slow),
                           first_drain_completion_us=drain_completions[0] if drain_completions else None,
                           drain_batches_us_and_qps=drain_batches)
    report = dict(rank=rank, scope_fields=['chunk_or_drain4', 'start_us', 'duration_us', 'count'],
                  slow_fields=['duration_us', 'operation', 'chunk_or_drain4', 'peer', 'qp', 'start_us'], aivs=result)
    (case/'rank10-queue-probe.json').write_text(json.dumps(report, indent=2) + '\n')
    return report
