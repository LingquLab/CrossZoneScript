"""Run the 28-QP EP32 benchmark and verify per-AIV workload and timing."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import statistics

import benchmark
import retest_two_groups

HOSTS = ('90.90.93.83', '90.90.93.86')
READ = r'''
import json
from pathlib import Path
import struct
import sys

path, first, bs = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
groups = (list(range(8)) + list(range(28, 34)), list(range(8, 16)) + list(range(34, 40)))
metrics = {name: [] for name in ('rank', 'last_doorbell', 'dedicated_plan', 'relay_plan',
                               'dedicated_submit', 'relay_submit', 'dedicated_cq', 'relay_cq')}
total_wqes = 0
relay_wqes = 0
for rank in range(first, first + 16):
    directory = path / f'rank{rank}'
    queues = json.loads((directory / 'rdma-queues.json').read_text())
    assert [q['sender_core'] for q in queues] == groups[0] + groups[1]
    for group in range(2):
        owned = queues[group * 14:(group + 1) * 14]
        assert all(q['target_lane'] == rank % 8 + group * 8 for q in owned)
        count = sum(q['payload_wqes'] for q in owned)
        assert count % 60 == 0
        base, remainder = divmod(count // 60, 14)
        assert [q['payload_wqes'] for q in owned] == [60 * (base + (i < remainder)) for i in range(14)]
    for q in queues:
        assert q['error'] == 0 and q['completed'] == q['producer'] == q['payload_wqes'] * 2
        assert q['cq_consumer'] == (60 if q['payload_wqes'] else 0)
        total_wqes += q['payload_wqes'] // 60
        if q['sender_core'] >= 28:
            relay_wqes += q['payload_wqes'] // 60
    rows = (directory / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    with (directory / 'events.bin').open('rb') as raw:
        for round_id in range(10, 60):
            row = json.loads(rows[round_id])
            assert (row['rank'], row['round'], row['bs'], row['sender_qps'], row['tick_hz']) == (rank, round_id, bs, 28, 10**9)
            assert row['verified'] and row['clock_aligned']
            cores = row['cores']
            entry = min(c['profile']['start'] for c in cores)
            metrics['rank'].append((round_id, max(c['profile']['end'] for c in cores) - entry))
            doorbells = []
            for q in queues:
                i = q['sender_core']
                core = cores[i]
                assert core['core'] == i and core['profile']['dropped'] == 0
                raw.seek(core['event_offset'])
                events = {}
                bells = 0
                for packed, stamp in struct.iter_unpack('<QQ', raw.read(core['profile']['count'] * 16)):
                    event = packed & 65535
                    events.setdefault(event, stamp)
                    bells += event == 108
                relay = i >= 28
                label = 'relay' if relay else 'dedicated'
                plan_start, plan_end = (1550, 1551) if relay else (12, 13)
                cq_start, cq_end = (1552, 1553) if relay else (38, 39)
                metrics[f'{label}_plan'].append(events[plan_end] - events[plan_start])
                assert bells == bool(q['payload_wqes'])
                if not bells:
                    continue
                assert events[plan_end] <= events[34] <= events[108] <= events[35] <= events[cq_start] <= events[cq_end]
                if relay:
                    assert events[35] <= events[1004]
                    if round_id == 59:
                        assert events[35] <= events[1500]
                    assert events[1315] <= events[cq_start] and events[cq_end] <= events[1000]
                metrics[f'{label}_submit'].append(events[35] - events[34])
                metrics[f'{label}_cq'].append(events[cq_end] - events[cq_start])
                doorbells.append(events[108] - entry)
            if doorbells:
                metrics['last_doorbell'].append(max(doorbells))
print(json.dumps(dict(metrics=metrics, total_wqes=total_wqes, relay_wqes=relay_wqes), separators=(',', ':')))
'''


def measure(summary, bs):
    def read(index):
        command = shlex.join(['python3', '-', str(benchmark.OUTPUT), str(16 * index), str(bs)])
        return json.loads(benchmark.ssh(HOSTS[index], command, payload=READ.encode(), timeout=120,
                                         stage=f'BS{bs} sender WQE and timing'))

    with ThreadPoolExecutor(2) as pool:
        halves = list(pool.map(read, range(2)))
    metrics = {key: halves[0]['metrics'][key] + halves[1]['metrics'][key] for key in halves[0]['metrics']}
    rank = metrics.pop('rank')
    assert len(rank) == 1600
    slowest = benchmark.timings([max(ns for round_id, ns in rank if round_id == i) / 1000 for i in range(10, 60)])
    return dict(core=round(summary['core_mean_us'], 3), rank=round(statistics.mean(ns for _, ns in rank) / 1000, 3),
                round_rank_max=[round(slowest[key], 3) for key in ('mean_us', 'p95_us', 'max_us')],
                **{f'{key}_us': round(statistics.mean(values) / 1000, 3) for key, values in metrics.items()},
                wqes=sum(half['total_wqes'] for half in halves), relay_wqes=sum(half['relay_wqes'] for half in halves),
                traces=summary['trace_count'])


def main(args):
    destination = Path(args['destination'])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    revision = args['revision']
    retest_two_groups.TOOLKIT = '/usr/local/Ascend/cann-9.3.0/set_env.sh'
    cases = {}
    for bs in args.get('batch_sizes', [32, 64, 128]):
        stage = f'full-bs{bs}-f50-{args.get("run_suffix", "send28")}'
        saved = destination / f'replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86' / 'summary.json'
        summary = retest_two_groups.main(dict(
            args, bs=bs, hosts=HOSTS, run_name=stage, route_mode='replicate4', route_blocks_per_round=1,
            verify_trace_identity=False, output_layout='receiver_global_expert_order_v1',
            saved_summary=saved if saved.is_file() else None,
        ))
        assert summary['passed'] and summary['verified_ranks'] == 32 and summary['clock_aligned']
        cases[bs] = measure(summary, bs)
        saved.with_name('send28-performance.json').write_text(json.dumps(cases[bs], indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(revision=revision, ranks=32, clock_aligned=True, warmup=10, measured=50,
                          cases=cases, green_results=str(destination)), separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
