"""Summarize receiver planning boundaries from saved final traces only."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
root = Path(cfg['directory'])
manifest = json.loads((root / 'ep32-single-last-trace-manifest.json').read_text())
assert manifest['revision'] == 'adb2e2ac14f26718d63abdc7d47d42bfd3a1bff5'
assert len(manifest['traces']) == 128

def stat(values):
    return {k: round(v, 3) for k, v in {
        'mean': statistics.mean(values), 'min': min(values), 'max': max(values)
    }.items()}

result = []
for bs in (32, 64, 128, 256):
    rows = []
    for item in manifest['traces']:
        if item['bs'] != bs:
            continue
        relative = Path(f'bs{bs}') / f"rank{item['rank']}" / 'dispatch.last.trace.json'
        assert item['file'] == relative.as_posix()
        data = (root / relative).read_bytes()
        assert hashlib.sha256(data).hexdigest() == item['sha256']
        events = [e for e in json.loads(data)['traceEvents'] if e.get('ph') == 'X']
        syncs = [e for e in events if e['name'] == 'receiver_info_sync']
        assert len(syncs) == 32
        for sync in syncs:
            start = sync['ts']
            end = start + sync['dur']
            children = [e for e in events if e['tid'] == sync['tid']
                        and e['ts'] >= start - .00001
                        and e['ts'] + e['dur'] <= end + .00001]
            done = max(e['ts'] + e['dur'] for e in children
                       if e['name'] in ('plan_directory_build', 'plan_state_init', 'receiver_count_publish'))
            durations = {name: sum(e['dur'] for e in children if e['name'] == name)
                         for name in ('plan_route_encode', 'receiver_count_publish',
                                      'plan_directory_build', 'plan_state_init')}
            rows.append({'rank': item['rank'], 'core': sync['tid'], 'duration': sync['dur'],
                         'after_directory_us': end - done, 'start': start, 'end': end,
                         **durations})
        if item['rank'] == 0:
            relevant = {'receiver_info_sync', 'receiver_count_publish', 'plan_route_encode',
                        'plan_directory_build', 'plan_state_init', 'plan_stats_read',
                        'plan_stats_prefix', 'receiver_prefix_publish',
                        'receiver_segment_publish', 'send_issue', 'submit_window',
                        'route_peer_flag_wait', 'route_remote_load'}
            example = [{'core': e['tid'], 'name': e['name'],
                        'start_us': round(e['ts'], 3), 'end_us': round(e['ts'] + e['dur'], 3),
                        'duration_us': round(e['dur'], 3)}
                       for e in events if e['tid'] in (0, 40, 41) and e['name'] in relevant]
    groups = {}
    for name, subset in (
        ('local_sources_cores0_15', [r for r in rows if r['core'] < 16]),
        ('peer_sources_cores41_55', [r for r in rows if r['core'] > 40]),
        ('coordinator_core40', [r for r in rows if r['core'] == 40]),
    ):
        groups[name] = {key: stat([r[key] for r in subset]) for key in (
            'duration', 'after_directory_us', 'plan_route_encode', 'receiver_count_publish',
            'plan_directory_build', 'plan_state_init')}
    result.append({'bs': bs, 'groups': groups, 'rank0_example': example})
Path('receiver-info-sync-analysis.json').write_text(json.dumps(result, indent=2))
print(json.dumps({'saved_analysis': str(Path('receiver-info-sync-analysis.json').resolve()),
                  'units': 'microseconds', 'cases': result}, separators=(',', ':')))
