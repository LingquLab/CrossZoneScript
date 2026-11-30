"""Compare sender and relay timing for two saved EP32 payload runs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark


HOSTS = ('90.90.93.83', '90.90.93.86')
READ = '''
import json
from pathlib import Path
import struct
import sys

root = Path(sys.argv[1])
first = int(sys.argv[2])
columns = ('planning', 'submit', 'encode', 'doorbell_to_cq', 'cq_wait', 'rank')
metrics = {key: [] for key in columns}
begins, arrivals, targets = [], [], []
for i in range(50):
    begins.append([])
    arrivals.append([])
    targets.append(set())
wqes = payload_bytes = 0
for rank in range(first, first + 16):
    folder = root / f'rank{rank}'
    queue = json.loads((folder / 'rdma-queues.json').read_text())
    wqes += sum(q['payload_wqes'] for q in queue)
    payload_bytes += sum(q['payload_bytes'] for q in queue)
    rows = (folder / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    model = json.loads((folder / 'clock-models.json').read_text())
    slope = (1 + model['local']['rate']) * (1 + model['bridge']['rate'])
    with (folder / 'events.bin').open('rb') as raw:
        for i, line in enumerate(rows[10:]):
            row = json.loads(line)
            assert row['verified'] and row['clock_aligned'] and row['tick_hz'] == 10**9
            targets[i].add(row['clock_target'])
            deadline = row['clock_local_deadline']
            cores = row['cores']
            metrics['rank'].append(max(c['profile']['end'] for c in cores) -
                                   min(c['profile']['start'] for c in cores))
            for core in cores[:40]:
                raw.seek(core['event_offset'])
                events = list(struct.iter_unpack('<QQ', raw.read(core['profile']['count'] * 16)))
                first_stamp = {}
                for packed, stamp in events:
                    first_stamp.setdefault(packed & 65535, stamp)
                if core['core'] < 16:
                    if 108 not in first_stamp:
                        continue
                    begins[i].append((first_stamp[108] - deadline) * slope)
                    for key, begin, end in (
                        ('planning', 12, 13), ('submit', 34, 35), ('encode', 105, 106),
                        ('doorbell_to_cq', 108, 39), ('cq_wait', 38, 39),
                    ):
                        metrics[key].append(first_stamp[end] - first_stamp[begin])
                elif 1004 in first_stamp:
                    watch = first_stamp[1004]
                    loads = [stamp for packed, stamp in events if packed & 65535 == 62 and stamp >= watch]
                    if loads:
                        arrivals[i].append((max(loads) - deadline) * slope)
assert all(len(x) == 1 for x in targets)
assert wqes % 60 == payload_bytes % 60 == 0
print(json.dumps(dict(metrics=metrics, begins=[min(x) for x in begins], loads=[max(x) for x in arrivals],
                      targets=[x.pop() for x in targets], wqes=wqes//60, bytes=payload_bytes//60)))
'''


def read_run(pool, bs, revision, tag):
    root = f'/root/ubx-replicate4-rdma-two-groups-bs32-{revision[:7]}/full-bs{bs}-f50-{tag}'

    def read(index):
        command = shlex.join(['python3', '-', root, str(index * 16)])
        return json.loads(benchmark.ssh(HOSTS[index], command, payload=READ.encode(),
                                        timeout=150, stage=f'BS{bs} payload SGE timing'))

    left, right = pool.map(read, range(2))
    assert left['targets'] == right['targets']
    metrics = {k: benchmark.timings([x / 1000 for x in left['metrics'][k] + right['metrics'][k]])
               for k in left['metrics']}
    # Pair source and destination by direction. Last relay load is issue after observing the flag.
    windows = [(end - start) / 1000 for source, dest in ((left, right), (right, left))
               for start, end in zip(source['begins'], dest['loads'])]
    metrics['doorbell_to_last_relay_load'] = benchmark.timings(windows)
    return dict(metrics=metrics, wqes=[left['wqes'], right['wqes']], bytes=[left['bytes'], right['bytes']])


def main(args):
    base_dir = Path(args['baseline_dir'])
    new_dir = Path(args['candidate_dir'])
    cases = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in args['batch_sizes']:
            summaries = [json.loads((folder / f'replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86'
                                      / 'receiver-sampling-performance.json').read_text(encoding='utf-8'))
                         for folder, revision in ((base_dir, args['baseline']), (new_dir, args['candidate']))]
            for result, revision in zip(summaries, (args['baseline'], args['candidate'])):
                assert result['revision'] == revision and result['bs'] == bs
                assert result['passed'] and result['verified_ranks'] == 32 and result['clock_aligned']
            for field in ('route_sha256', 'runtime_revision', 'rdma_gid_indexes', 'hosts'):
                assert summaries[0][field] == summaries[1][field], field
            before = read_run(pool, bs, args['baseline'], args['baseline_tag'])
            after = read_run(pool, bs, args['candidate'], args['candidate_tag'])
            assert before['wqes'] == after['wqes'] and before['bytes'] == after['bytes']
            cases[bs] = dict(before=before, after=after)
    (new_dir / 'payload-sge-comparison.json').write_text(json.dumps(cases, indent=2) + '\n', encoding='utf-8')
    columns = ('planning', 'submit', 'encode', 'doorbell_to_cq', 'cq_wait', 'rank', 'doorbell_to_last_relay_load')
    compact = {bs: dict(bytes=row['after']['bytes'], wqes=row['after']['wqes'],
                        values=[[round(row[mode]['metrics'][key][stat], 3)
                                 for key in columns for stat in ('mean_us', 'p95_us')]
                                for mode in ('before', 'after')]) for bs, row in cases.items()}
    print(json.dumps(dict(columns=columns, stats=['mean_us', 'p95_us'], cases=compact), separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
