"""Compare MTE issue and drain times in the saved EP16 full traces."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import statistics

from run_and_save import DEST


def compare(raw):
    markers = defaultdict(list)
    for event in json.loads(raw)['traceEvents']:
        if event['ph'] != 'i' or event['tid'] >= 24:
            continue
        marker = event['args']['event']
        if marker in (64, 65, 1004, 1005, 1546, 1547):
            markers[event['pid'], event['tid']].append((marker, event['ts']))
    assert set(markers) == {(rank, core) for rank in range(16) for core in range(24)}
    metrics = defaultdict(list)
    drains = {}
    relay_counts = {}
    for key, events in markers.items():
        timestamps = defaultdict(list)
        for marker, timestamp in events:
            timestamps[marker].append(timestamp)
        source_begin, source_end = timestamps[64][0], timestamps[65][0]
        drain_begin, = timestamps[1546]
        drain_end, = timestamps[1547]
        assert source_begin <= source_end <= drain_begin <= drain_end
        metrics['source_issue'].append(source_end - source_begin)
        metrics['after_source_to_drain'].append(drain_begin - source_end)
        metrics['drain_start'].append(drain_begin)
        metrics['drain_end'].append(drain_end)
        metrics['drain'].append(drain_end - drain_begin)
        relay_counts[key] = len(timestamps[64]) - 1
        if timestamps[1004]:
            watch_start, = timestamps[1004]
            watch_end, = timestamps[1005]
            assert source_end <= watch_start <= timestamps[64][1] <= watch_end <= drain_begin
            metrics['watch_to_first_issue'].append(timestamps[64][1] - watch_start)
        drains[key] = [drain_begin, drain_end]
    return metrics, drains, relay_counts


def rounded(values):
    return [round(value, 3) for value in values]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    checksums = args['sha256']
    results = []
    for bs in (128, 256):
        per_revision = {}
        per_aiv = {}
        task_counts = {}
        for revision in ('fe5dc38', '2858e9f'):
            raw = (DEST / revision / f'bs{bs}-rdma25.last.trace.json').read_bytes()
            assert hashlib.sha256(raw).hexdigest() == checksums[revision][str(bs)]
            metrics, per_aiv[revision], task_counts[revision] = compare(raw)
            per_revision[revision] = {
                name: rounded([statistics.mean(values), statistics.quantiles(values, n=20,
                               method='inclusive')[18], max(values)])
                for name, values in metrics.items()
            }
        assert task_counts['fe5dc38'] == task_counts['2858e9f']
        old, new = (per_aiv[revision] for revision in ('fe5dc38', '2858e9f'))
        key = max(old, key=lambda core: abs((old[core][1]-old[core][0])-(new[core][1]-new[core][0])))
        results.append(dict(bs=bs, senders=len(old), relay_tokens=sum(task_counts['fe5dc38'].values()),
                            timings_us=per_revision,
                            largest_drain_change=dict(rank=key[0], aiv=key[1],
                                                      old=rounded(old[key]), new=rounded(new[key]))))
    print(json.dumps(dict(stats=['mean', 'p95', 'max'], results=results), separators=(',', ':')))


if __name__ == '__main__':
    main()
