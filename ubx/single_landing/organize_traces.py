"""Move only this experiment's manifest-listed traces into one subdirectory."""
import argparse
import hashlib
import json
from pathlib import Path


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
root = Path(cfg['directory'])
assert root.is_absolute() and root.is_dir() and not root.is_symlink()
destination = root / 'ep32-single-landing-adb2e2ac-round59'
assert not destination.is_symlink()
manifest_name = 'ep32-single-last-trace-manifest.json'
source_manifest = root / manifest_name
target_manifest = destination / manifest_name
manifest_path = source_manifest if source_manifest.exists() else target_manifest
assert manifest_path.is_file() and not manifest_path.is_symlink()
manifest_bytes = manifest_path.read_bytes()
manifest = json.loads(manifest_bytes)
assert manifest['revision'] == 'adb2e2ac14f26718d63abdc7d47d42bfd3a1bff5'
assert manifest['last_trace_round'] == 59 and manifest['trace_count'] == 128
assert len(manifest['traces']) == 128
assert {(t['bs'], t['rank']) for t in manifest['traces']} == {
    (bs, rank) for bs in (32, 64, 128, 256) for rank in range(32)
}


def check_file(path, digest):
    assert path.is_file() and not path.is_symlink()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


entries = []
for record in manifest['traces']:
    relative = Path(f"bs{record['bs']}") / f"rank{record['rank']}" / 'dispatch.last.trace.json'
    assert record['file'] == relative.as_posix() and record['round'] == 59
    source, target = root / relative, destination / relative
    for path in (source, target):
        assert not path.parent.is_symlink() and not path.parent.parent.is_symlink()
        if path.exists():
            check_file(path, record['sha256'])
    assert source.exists() or target.exists()
    entries.append((source, target, record['sha256']))
if target_manifest.exists():
    assert not target_manifest.is_symlink() and target_manifest.read_bytes() == manifest_bytes

for source, target, digest in entries:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.exists():
        if target.exists():
            check_file(target, digest)
            source.unlink()
        else:
            source.rename(target)
    check_file(target, digest)

destination.mkdir(parents=True, exist_ok=True)
if source_manifest.exists():
    if target_manifest.exists():
        source_manifest.unlink()
    else:
        source_manifest.rename(target_manifest)
assert target_manifest.read_bytes() == manifest_bytes

# Remove only empty directories formerly containing our moved traces.
for directory in sorted({p for source, _, _ in entries for p in (source.parent, source.parent.parent)},
                        key=lambda p: len(p.parts), reverse=True):
    if directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()

print(json.dumps({
    'destination': str(destination.resolve()), 'trace_count': len(entries),
    'last_trace_round': 59, 'sha256_verified': True,
    'manifest': str(target_manifest.resolve()),
    'scope': 'Only manifest-listed traces and their manifest moved; other files preserved',
}, separators=(',', ':')))
