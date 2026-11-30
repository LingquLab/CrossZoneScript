"""Run the EP32 receiver flag sampling comparison and retain both trace sets."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import retest_two_groups

HOSTS = ('90.90.93.83', '90.90.93.86')
BASELINE = '443c0696a4b27c97e09994a89e50227ac08d6ee2'
READ = r'''
import json, struct, sys
from pathlib import Path

path, first, bs = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
values = {name: [[] for _ in range(50)] for name in (
    'rank', 'local_first_load', 'peer_first_load', 'local_drain_end', 'peer_drain_end')}
for rank in range(first, first + 16):
    directory = path / f'rank{rank}'
    rows = (directory / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    with (directory / 'events.bin').open('rb') as raw:
        for i, line in enumerate(rows[10:]):
            row = json.loads(line)
            assert (row['rank'], row['bs'], row['round'], row['tick_hz']) == (rank, bs, i + 10, 10**9)
            assert row['verified'] and row['clock_aligned']
            cores = row['cores']
            assert [core['core'] for core in cores] == list(range(56))
            values['rank'][i].append(max(c['profile']['end'] for c in cores) - min(c['profile']['start'] for c in cores))
            for core in cores[:16] + cores[40:]:
                raw.seek(core['event_offset'])
                assert not core['profile']['dropped']
                events = {}
                for event, stamp in struct.iter_unpack('<QQ', raw.read(core['profile']['count'] * 16)):
                    events.setdefault(event & 65535, stamp)
                stem = 'local' if core['core'] < 16 else 'peer'
                if 1141 in events:
                    assert events[1004] <= events[1141] <= events[1545]
                    values[f'{stem}_first_load'][i].append(events[1141] - events[1004])
                    values[f'{stem}_drain_end'][i].append(events[1545] - events[1004])
print(json.dumps(values, separators=(',', ':')))
'''


def read_metrics(output, bs):
    def read(index):
        command = shlex.join(['python3', '-', str(output), str(16 * index), str(bs)])
        return json.loads(benchmark.ssh(HOSTS[index], command, payload=READ.encode(), timeout=120,
                                        stage=f'BS{bs} receiver sampling timing'))

    with ThreadPoolExecutor(2) as pool:
        halves = list(pool.map(read, range(2)))
    joined = {key: [a + b for a, b in zip(halves[0][key], halves[1][key])] for key in halves[0]}
    assert all(len(row) == 32 for row in joined['rank'])
    metrics = {key: benchmark.timings([tick / 1000 for row in rounds for tick in row])
               for key, rounds in joined.items()}
    metrics['round_rank_max'] = benchmark.timings([max(row) / 1000 for row in joined['rank']])
    return metrics


def main(args):
    destination = Path(args['destination'])
    assert destination.is_absolute()
    revisions = dict(candidate=args['revision'], baseline=BASELINE)
    retest_two_groups.TOOLKIT = '/usr/local/Ascend/cann-9.3.0/set_env.sh'
    cases = {}
    for mode in args.get('modes', ['candidate', 'baseline']):
        revision = revisions[mode]
        target = destination / mode
        target.mkdir(parents=True, exist_ok=True)
        rows = cases[mode] = {}
        for bs in args.get('batch_sizes', [32, 64, 128]):
            run_name = f'full-bs{bs}-f50-{args.get("run_suffix", "receiver-sample8")}'
            saved = target / f'replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86' / 'summary.json'
            report_path = saved.with_name('receiver-sampling-performance.json')
            if report_path.is_file():
                summary = json.loads(report_path.read_text(encoding='utf-8'))
                metrics = summary['receiver_sampling_metrics']
            else:
                summary = retest_two_groups.main(dict(
                    args, revision=revision, bs=bs, hosts=HOSTS, destination=str(target), run_name=run_name,
                    route_mode='replicate4', route_blocks_per_round=1, verify_trace_identity=False,
                    output_layout=args.get('output_layout', 'receiver_global_expert_order_v1'),
                    saved_summary=saved if saved.is_file() else None,
                    mode=args.get('mode', 'initial'),
                ))
                metrics = read_metrics(benchmark.OUTPUT, bs)
                report = dict(summary, receiver_sampling_metrics=metrics)
                report_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
            assert summary['revision'] == revision and summary['bs'] == bs
            assert summary['passed'] and summary['verified_ranks'] == 32 and summary['clock_aligned']
            rows[bs] = dict(core=round(summary['core_mean_us'], 3), traces=summary['trace_count'],
                            **{key: [round(stat[field], 3) for field in ('mean_us', 'p95_us')]
                               for key, stat in metrics.items()})
    print(json.dumps(dict(revisions=revisions, ranks=32, clock_aligned=True, warmup=10, measured=50,
                          cases=cases, green_results=str(destination)), separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
