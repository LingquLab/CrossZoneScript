"""Run and verify the four authorized cases in the candidate's isolated namespace."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision = cfg.get('revision', '9d830aaae91cd01362568bde982f418c77f686cc')
families = {'9d830aaae91cd01362568bde982f418c77f686cc': 'localdirect',
            '8931082837817b6d0ff5c3b5a77b8e43cc465221': 'bitmap'}
family = families[revision]
namespace = Path('ep32-' + family + '-' + revision[:7]).resolve()
scripts = Path(__file__).resolve().parent
active = json.loads((namespace / 'single-active-state.json').read_text(encoding='utf-8'))
assert active['revision'] == revision and active['stage'] == 'build-finished'
assert all(row['exit'] == 0 for row in active['results'])
status = namespace / (family + '-matrix-state.json' if family == 'bitmap' else 'direct-matrix-state.json')
assert not status.exists(), 'Inspect the existing matrix receipt before repeating'
record = {'revision': revision, 'status': 'RUNNING', 'stage': 'starting', 'cases': []}


def save():
    status.write_text(json.dumps(record, indent=2), encoding='utf-8')


def invoke(label, entry, arguments, timeout):
    record['stage'] = label
    save()
    args = namespace / (label + '-args.json')
    args.write_text(json.dumps(arguments), encoding='utf-8')
    with (namespace / (label + '.stdout')).open('wb') as out, (namespace / (label + '.stderr')).open('wb') as err:
        result = subprocess.run([sys.executable, str(scripts / entry), '--args-file', str(args)],
                                cwd=namespace, stdout=out, stderr=err, timeout=timeout)
    assert result.returncode == 0, 'Inspect saved ' + label + ' logs before repeating'


try:
    save()
    for bs in (32, 64, 128, 256):
        invoke('cleanup-bs' + str(bs), 'cleanup.py', {}, 120)
        invoke('run-bs' + str(bs), 'run_case.py', {'bs': bs, 'attempt': 1,
                                                'port_base': 42000 if family == 'bitmap' else 34000}, 1050)
        invoke('collect-bs' + str(bs), 'collect_case.py', {'bs': bs}, 420)
        summary_path = namespace / 'ep32-single-results' / revision / ('bs' + str(bs)) / 'verified-summary.json'
        result = json.loads(summary_path.read_text(encoding='utf-8'))
        assert result['passed'] and result['revision'] == revision and result['bs'] == bs
        assert result['clock_aligned'] and result['profile_mode'] == 'full'
        assert (result['warmup'], result['measured'], result['trace_count'], result['last_trace_round']) == (10, 50, 32, 59)
        assert all(result['matching_device_binaries'].values())
        ranks = []
        for archive in result['archives']:
            target = Path(archive['target'])
            if not target.is_absolute():
                target = namespace / target
            for directory in target.glob('rank*'):
                if not directory.is_dir():
                    continue
                rank = int(directory.name[4:])
                ranks.append(rank)
                rows = [json.loads(line) for line in (directory / 'rounds.jsonl').read_text(encoding='utf-8').splitlines()]
                assert len(rows) == 60
                for row in rows:
                    assert row['verified'] and row['revision'] == revision
                    assert row['route_owner_layout'] == 'contiguous4_v1'
                    assert row['local_sender_mode'] == 'direct_v1' and row['route_connections'] == 7
                    if family == 'bitmap':
                        assert row['forwarding_protocol'] == 'bitmap_header_v1'
                        assert row['mirror_layout'] == 'remote_bitmap_v1'
                        assert row['role_partition'] == [24, 16, 16]
                        assert row['local_sender_cores'] == list(range(8 if bs == 32 else 20))
                trace_path = directory / 'dispatch.last.trace.json'
                raw = trace_path.read_bytes()
                trace = json.loads(raw)
                metadata = trace['metadata']
                assert metadata['round'] == 59 and metadata['revision'] == revision
                assert metadata['route_owner_layout'] == 'contiguous4_v1' and metadata['local_sender_mode'] == 'direct_v1'
                if family == 'bitmap':
                    assert metadata['forwarding_protocol'] == 'bitmap_header_v1'
                    assert metadata['mirror_layout'] == 'remote_bitmap_v1'
                    events = trace['traceEvents']
                    for label in ('relay_bitmap_publish', 'relay_bitmap_wait', 'route_relay_load_issue'):
                        assert Counter(event['tid'] for event in events
                                       if event.get('ph') == 'X' and event.get('name') == label) == {core: 1 for core in range(24)}
                    assert Counter(event['tid'] for event in events if event.get('name') == 'route_peer_flag_observed') == {
                        core: 1 for core in list(range(24)) + list(range(40, 56))}
                assert any(event.get('name') == 'planning' for event in trace['traceEvents'])
                expected = next(t for t in result['traces'] if t['rank'] == rank)
                assert hashlib.sha256(raw).hexdigest() == expected['sha256']
        assert sorted(ranks) == list(range(32))
        record['cases'].append({key: result[key] for key in ('bs', 'passed', 'warmup', 'measured', 'trace_count',
                               'last_trace_round', 'slowest_rank', 'rank_entry_skew', 'collection')})
        save()
    record.update(status='EXITED', stage='complete')
    save()
except Exception as error:
    record.update(status='FAILED', error=str(error))
    save()

report = {'revision': revision, 'status': record['status'], 'stage': record['stage'],
          'cases': [{key: case[key] for key in ('bs', 'passed', 'trace_count', 'last_trace_round', 'slowest_rank')}
                    for case in record['cases']], 'evidence': str(status)}
if 'error' in record:
    report['error'] = record['error']
output = json.dumps(report, separators=(',', ':'))
assert len(output.encode()) < 3800
print(output)
raise SystemExit(0 if record['status'] == 'EXITED' else 1)
