"""Package only the verified clock/full-profile traces and their timing metadata."""
import hashlib
import io
import json
import pathlib
import sys
import tarfile

REVISION = 'bb044335ad4ca2133c1858523a624f8e5f2792ff'
root = pathlib.Path('/root/deepep-rdma-' + REVISION[:12])
index = int(sys.argv[1])
assert index in (0, 1)
members = []
for bs in (32, 64, 128):
    directory = root / 'results' / ('rdma-clock-full-bs' + str(bs) + '-01-host' + str(index))
    result = json.loads((directory / 'host-result.json').read_text())
    assert result['passed'] and result['clock_aligned'] and result['profile_mode'] == 'full'
    assert result['revision'] == REVISION and result['measured'] == 30
    assert len(result['ranks']) == 16
    for name in ('host-result.json', 'clock-performance.json'):
        members.append((directory / name, 'bs' + str(bs) + '/host' + str(index) + '/' + name))
    for row in result['ranks']:
        rank = row['rank']
        assert index * 16 <= rank < (index + 1) * 16 and row['verified']
        rankdir = directory / ('rank' + str(rank))
        trace = rankdir / 'dispatch.last.trace.json'
        raw = trace.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row['trace_sha256']
        metadata = json.loads(raw)['metadata']
        assert metadata['revision'] == REVISION and metadata['clock_aligned'] and metadata['round'] == 39
        for name in ('dispatch.last.trace.json', 'clock-models.json', 'core-total-records.json'):
            members.append((rankdir / name, 'bs' + str(bs) + '/rank' + str(rank) + '/' + name))
manifest = []
for path, name in members:
    data = path.read_bytes()
    manifest.append({'file': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
assert len(manifest) == 150
exports = root / 'exports'
exports.mkdir(exist_ok=True)
archive = exports / ('rdma-clock-full-traces-host' + str(index) + '.tar.gz')
payload = json.dumps({'revision': REVISION, 'host_index': index, 'files': manifest}, indent=2).encode()
with tarfile.open(archive, 'x:gz') as bundle:
    for path, name in members:
        bundle.add(path, arcname=name, recursive=False)
    info = tarfile.TarInfo('manifests/host' + str(index) + '.json')
    info.size = len(payload)
    bundle.addfile(info, io.BytesIO(payload))
hasher = hashlib.sha256()
with archive.open('rb') as source:
    for chunk in iter(lambda: source.read(8 * 1024 * 1024), b''):
        hasher.update(chunk)
print(json.dumps({'host_index': index, 'archive': str(archive), 'bytes': archive.stat().st_size,
                  'sha256': hasher.hexdigest(), 'files': len(manifest), 'traces': 48}))
