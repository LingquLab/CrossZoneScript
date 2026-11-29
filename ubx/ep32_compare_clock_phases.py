"""Read the two verified green-local trace bundles; never launch hardware."""
import argparse
from collections import defaultdict
import hashlib
import json
import pathlib
import statistics

from ssh_login import is_selected_green

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
bs = args.get('bs', 32)
assert type(bs) is int and bs in (32, 64, 128)
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)

VARIANTS = {
    'old': ('ep32-clock-full-6863d3b', '6863d3b1017e7870a10f69a937488ca13b5481fd'),
    'new': ('ep32-rdma-clock-full-b776d5d', 'b776d5d27f4fd394860e0aa2c8a238d2ae2b8fbe'),
}


def stats(values):
    ordered = sorted(values)
    at = .95 * (len(ordered) - 1)
    low = int(at)
    return {'n': len(values), 'mean': round(statistics.mean(values), 4),
            'p50': round(statistics.median(values), 4),
            'p95': round(ordered[low] + (ordered[min(low+1, len(ordered)-1)]-ordered[low])*(at-low), 4),
            'max': round(max(values), 4)}


def analyze(label, directory, revision, batch):
    root = pathlib.Path('artifacts') / directory
    collection = json.loads((root / 'collection.json').read_text())
    assert collection['passed'] and collection['traces'] == 96
    expected = {}
    for index in range(2):
        manifest = json.loads((root / 'manifests' / ('host'+str(index)+'.json')).read_text())
        assert manifest['revision'] == revision and manifest['host_index'] == index
        expected.update({entry['file']: entry for entry in manifest['files']})
    values, core_rows = defaultdict(list), []
    for rank in range(32):
        relative = 'bs'+str(batch)+'/rank'+str(rank)+'/dispatch.last.trace.json'
        raw = (root / relative).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == expected[relative]['sha256']
        trace = json.loads(raw)
        meta = trace['metadata']
        assert meta['revision'] == revision and meta['clock_aligned'] and meta['round'] == 39
        events = [e for e in trace['traceEvents'] if e.get('ph') == 'X']
        assert len([e for e in events if e['name'] == 'core_total']) == 56
        by_core = defaultdict(lambda: defaultdict(list))
        for event in events:
            if event['tid'] >= 56:
                continue
            assert event['args']['round'] == 39 and event['dur'] >= 0
            role = event['args']['role']
            values[role+'/'+event['name']].append(event['dur'])
            by_core[event['tid']][event['name']].append(event)
        for core, names in by_core.items():
            total = names['core_total'][0]
            role = total['args']['role']
            row = {'rank': rank, 'core': core, 'role': role, 'duration': total['dur'], 'phases': {}}
            for name, group in names.items():
                row['phases'][name] = sum(e['dur'] for e in group)
            # These gaps share the same boundaries in both binaries. They are
            # sequential gaps on one core, not additive global critical paths.
            if role == 'remote_sender':
                pairs = [('before_encode', 'submit_window', 'wqe_encode_setup'),
                         ('publish_after_encode', 'wqe_encode_drain', 'submit_window')]
                for name, left, right in pairs:
                    if len(names[left]) == len(names[right]) == 1:
                        a, b = names[left][0], names[right][0]
                        value = (b['ts'] - a['ts'] if name == 'before_encode'
                                 else b['ts'] + b['dur'] - a['ts'] - a['dur'])
                        assert value >= -.001
                        values[role+'/'+name].append(value)
                        row['phases'][name] = value
                for name in ('planning', 'submit_window', 'send_completion_wait', 'final_output_drain'):
                    if len(names[name]) == 1:
                        event = names[name][0]
                        value = event['ts'] + event['dur'] - total['ts']
                        values[role+'/'+name+'_end_from_entry'].append(value)
            core_rows.append(row)
    return {'revision': revision, 'bs': batch, 'round': 39, 'trace_ranks': 32,
            'scope': 'one saved measured round; nested phases must not be summed',
            'phases': {name: stats(samples) for name, samples in values.items()},
            'longest_core': max(core_rows, key=lambda row: row['duration']), 'cores': core_rows}


report = {}
for batch in (32, 64, 128):
    report[str(batch)] = {label: analyze(label, directory, revision, batch)
                          for label, (directory, revision) in VARIANTS.items()}
pathlib.Path('ep32-clock-phase-comparison.json').write_text(json.dumps(report), encoding='utf-8')
case = report[str(bs)]
names = ['planning', 'qp_prefetch_issue', 'qp_restore_finish', 'before_encode',
         'wqe_encode_drain', 'publish_after_encode', 'cq_retire', 'send_completion_wait']
compact = []
for name in names:
    key = 'remote_sender/'+name
    if all(key in case[label]['phases'] for label in VARIANTS):
        compact.append([name, *[round(case[label]['phases'][key]['mean'], 3) for label in VARIANTS]])
result = {'bs': bs, 'round': 39, 'cols': ['phase', 'old_us', 'new_us'], 'remote_sender_means': compact}
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
