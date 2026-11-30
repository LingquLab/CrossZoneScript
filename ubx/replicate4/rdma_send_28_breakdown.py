"""Compare dedicated and relay doorbell stages at the same rank, round, group and WQE count."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import statistics

import benchmark


FIELDS = ('entry_plan', 'planning', 'qp_prefetch', 'qp_restore', 'prepare', 'submit', 'metadata',
          'queue_state', 'pending', 'stop_prepare', 'stop_publish', 'encode', 'reg_issue',
          'encode_drain', 'sq_body', 'sq_head', 'doorbell_entry', 'doorbell_write')
REMOTE = r'''
from collections import defaultdict
from pathlib import Path
import json, statistics, struct, sys

root, first, bs = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
pairs = ((115, 116), (1216, 1217), (1218, 1219), (1220, 1221), (1222, 1223), (105, 106),
         (1212, 1213), (1214, 1215), (1224, 1225), (1226, 1227))
summed = [[], []]
matched = [[], []]
wqes = [[], []]
all_dedicated_first = 0
for rank in range(first, first + 16):
    path = root / f'full-bs{bs}-f50-send28' / f'rank{rank}'
    queues = json.loads((path / 'rdma-queues.json').read_text())
    rows = (path / 'rounds.jsonl').read_text().splitlines()[10:]
    assert len(queues) == 28 and len(rows) == 50
    with (path / 'events.bin').open('rb') as raw:
        for row_text in rows:
            row = json.loads(row_text)
            assert row['rank'] == rank and row['bs'] == bs and row['tick_hz'] == 10**9
            rank_entry = min(core['profile']['start'] for core in row['cores'])
            buckets = defaultdict(lambda: [[], []])
            bells = [[], []]
            for q in queues:
                if not q['payload_wqes']:
                    continue
                i = q['sender_core']
                relay = int(i >= 28)
                core = row['cores'][i]
                raw.seek(core['event_offset'])
                events = {}
                for event, stamp in struct.iter_unpack('<QQ', raw.read(core['profile']['count'] * 16)):
                    events.setdefault(event & 65535, stamp)
                start, end = (1550, 1551) if relay else (12, 13)
                assert events[34] <= events[108] <= events[109] <= events[35]
                entry_to_bell = events[108] - rank_entry
                durations = [events[start] - rank_entry, events[end] - events[start],
                             events[1231] - events[1230], events[1233] - events[1232],
                             events[33] - events[32], events[35] - events[34],
                             *(events[b] - events[a] for a, b in pairs), entry_to_bell, events[109] - events[108]]
                assert min(durations) >= 0
                count = q['payload_wqes'] // 60
                wqes[relay].append(count)
                summed[relay].append(durations)
                buckets[q['target_lane'], count][relay].append(durations)
                bells[relay].append(events[108])
            if all(bells):
                all_dedicated_first += max(bells[0]) < min(bells[1])
            for dedicated, relay in buckets.values():
                if dedicated and relay:
                    for role, samples in enumerate((dedicated, relay)):
                        matched[role].append([statistics.mean(col) for col in zip(*samples)])

def combine(parts):
    return [[len(part), [sum(col) for col in zip(*part)]] for part in parts]

print(json.dumps(dict(all=combine(summed), matched=combine(matched), wqes=[sum(part) for part in wqes],
                      all_dedicated_first=all_dedicated_first), separators=(',', ':')))
'''


def main():
    hosts = ('90.90.93.83', '90.90.93.86')
    root = '/root/ubx-replicate4-rdma-two-groups-bs32-3c62199'
    results = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in (32, 64, 128):
            def read(index):
                command = shlex.join(['python3', '-', root, str(index * 16), str(bs)])
                return json.loads(benchmark.ssh(hosts[index], command, payload=REMOTE.encode(), timeout=80,
                                                 stage=f'BS{bs} doorbell breakdown'))

            halves = list(pool.map(read, range(2)))

            def aggregate(field):
                result = []
                for left, right in zip(*(half[field] for half in halves)):
                    count = left[0] + right[0]
                    result.append([count, [round((a + b) / count / 1000, 3) for a, b in zip(left[1], right[1])]])
                return result

            combined = aggregate('all')
            paired = aggregate('matched')
            results[bs] = dict(all=combined, matched=paired,
                               wqes_mean=[round(sum(half['wqes'][i] for half in halves) / combined[i][0], 3)
                                          for i in range(2)],
                               all_dedicated_first=sum(half['all_dedicated_first'] for half in halves))
    print(json.dumps(dict(columns=FIELDS, cases=results), separators=(',', ':')))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    parser.parse_args()
    main()
