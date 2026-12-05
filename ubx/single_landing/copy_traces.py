"""Copy the verified final-round traces to the user's Windows directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
destination = Path(cfg['destination'])
assert destination.is_absolute()
revision = 'adb2e2ac14f26718d63abdc7d47d42bfd3a1bff5'
harness = '96a9e4211fce493cb61678a18d22b62034a56654'
source_root = Path('ep32-single-results') / revision
entries = []
for bs in (32, 64, 128, 256):
    source = source_root / f'bs{bs}'
    summary = json.loads((source / 'verified-summary.json').read_text(encoding='utf-8'))
    assert summary['passed'] and summary['revision'] == revision
    assert summary['test_harness_revision'] == harness
    assert summary['last_trace_round'] == 59 and summary['trace_count'] == 32
    assert sorted(t['rank'] for t in summary['traces']) == list(range(32))
    for trace in summary['traces']:
        rank = trace['rank']
        relative = Path(f'bs{bs}') / f'rank{rank}' / 'dispatch.last.trace.json'
        original = source / f'host{rank // 16}' / f'rank{rank}' / relative.name
        assert original.is_file() and not original.is_symlink()
        digest = hashlib.sha256(original.read_bytes()).hexdigest()
        assert digest == trace['sha256']
        target = destination / relative
        assert not target.is_symlink()
        if target.exists():
            assert target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest
        entries.append((original, target, {
            'bs': bs, 'rank': rank, 'round': 59,
            'file': relative.as_posix(), 'sha256': digest,
            'bytes': original.stat().st_size,
        }))

assert len(entries) == 128
for original, target, record in entries:
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        shutil.copyfile(original, target)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == record['sha256']

manifest = {
    'revision': revision, 'test_harness_revision': harness,
    'last_trace_round': 59, 'trace_count': len(entries),
    'traces': [entry[2] for entry in entries],
}
manifest_path = destination / 'ep32-single-last-trace-manifest.json'
assert not manifest_path.is_symlink()
manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
print(json.dumps({
    'destination': str(destination.resolve()), 'trace_count': len(entries),
    'cases': [32, 64, 128, 256], 'ranks_per_case': 32,
    'last_trace_round': 59, 'sha256_verified': True,
    'bytes': sum(entry[2]['bytes'] for entry in entries),
    'manifest': str(manifest_path.resolve()),
}, separators=(',', ':')))
