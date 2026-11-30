"""Measure relay drain and identify last arrivals from saved EP32 raw profiles."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark


READ = r'''
import json
from pathlib import Path
import struct
import sys

root, first, mode, bs = sys.argv[1:]
first, bs = int(first), int(bs)
rows = []
for rank in range(first, first + 16):
    path = Path(root) / f'full-bs{bs}-f50-expert-{mode}' / f'rank{rank}'
    records = (path / 'rounds.jsonl').read_text().splitlines()
    assert len(records) == 60
    with (path / 'events.bin').open('rb') as raw:
        for round_id in range(10, 60):
            record = json.loads(records[round_id])
            assert (record['rank'], record['round'], record['bs']) == (rank, round_id, bs)
            assert record['direct_expert_writes'] == (mode == 'direct') and record['verified']
            cores = record['cores']
            assert [c['core'] for c in cores] == list(range(56)) and record['tick_hz'] == 10**9
            entry = min(c['profile']['start'] for c in cores)
            end = max(c['profile']['end'] for c in cores)
            arrivals = []
            drains = []
            for core in cores:
                i = core['core']
                count = core['profile']['count']
                raw.seek(core['event_offset'])
                events = {event & 65535: stamp for event, stamp in struct.iter_unpack('<QQ', raw.read(count * 16))
                          if event & 65535 in (1000, 1314, 1315)}
                arrivals.append(events[1000] - entry)
                if 16 <= i < 40:
                    drains.append((events[1314] - entry, events[1315] - entry))
            rows.append((rank, round_id, end - entry, arrivals, drains))
print(json.dumps(rows, separators=(',', ':')))
'''


def group(core):
    if core < 16:
        return 'sender'
    if core < 24:
        return 'local_relay'
    if core < 28:
        return 'route_relay'
    if core < 40:
        return 'payload_relay'
    return 'receiver'


def last_core(row):
    return max(range(56), key=row[3].__getitem__)


def summarize(rows):
    assert len(rows) == 1600
    slowest_ranks = [max((row for row in rows if row[1] == i), key=lambda row: row[2]) for i in range(10, 60)]
    critical = [row for row in slowest_ranks if 16 <= last_core(row) < 40]
    waits = {name: [] for name in ('local_relay', 'route_relay', 'payload_relay')}
    peak = None
    for rank, round_id, span, arrivals, drains in rows:
        last = max(arrivals)
        for core, (begin, end) in enumerate(drains, 16):
            assert begin <= end <= arrivals[core]
            waits[group(core)].append((end - begin) / 1000)
            if peak is None or end - begin > peak[0]:
                peak = (end - begin, rank, round_id, core, last - arrivals[core], begin, end)

    def counts(samples):
        return dict(Counter(group(last_core(row)) for row in samples))

    def stats(values):
        result = benchmark.timings(values)
        return [round(result[key], 3) for key in ('mean_us', 'p95_us', 'max_us')]

    return dict(drain={name: stats(values) for name, values in waits.items()},
                last_rank_arrival=counts(rows), last_slowest_rank_arrival=counts(slowest_ranks),
                critical_relay_drain_mean_us=(round(sum(row[4][last_core(row) - 16][1] -
                    row[4][last_core(row) - 16][0] for row in critical) / len(critical) / 1000, 3)
                    if critical else None),
                peak=[round(peak[0] / 1000, 3), *peak[1:4], *(round(x / 1000, 3) for x in peak[4:])])


def main(args):
    root = '/root/ubx-replicate4-rdma-two-groups-bs32-d54f5ef'
    hosts = ('90.90.93.83', '90.90.93.86')
    output = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in (64, 128):
            for mode in ('mirror', 'direct'):
                def read(index):
                    command = shlex.join(['python3', '-', root, str(index * 16), mode, str(bs)])
                    return json.loads(benchmark.ssh(hosts[index], command, payload=READ.encode(), timeout=65,
                                                    stage=f'BS{bs} {mode} relay drain'))
                output[f'{mode}-{bs}'] = summarize([row for half in pool.map(read, range(2)) for row in half])
    print(json.dumps(dict(drain_columns=['mean_us', 'p95_us', 'max_us'], peak_columns=[
        'wait_us', 'rank', 'round', 'aiv', 'before_last_sync_us', 'begin_us', 'end_us'], cases=output),
        separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')))
