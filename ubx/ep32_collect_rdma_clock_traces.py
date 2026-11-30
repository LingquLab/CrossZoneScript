"""SCP the two scoped bundles to green, extract and verify every selected file."""
import concurrent.futures
import hashlib
import json
import pathlib
import subprocess
import tarfile
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)

HOSTS = ['90.90.93.86', '90.90.93.83']
destination = pathlib.Path.cwd() / 'artifacts' / 'ep32-rdma-clock-full-bb04433'
destination.mkdir(parents=True, exist_ok=False)
downloads = destination / 'archives'
downloads.mkdir()
remote_script = pathlib.Path(__file__).with_name('ep32_remote_rdma_trace_bundle.py').read_bytes()


def collect(index):
    host = HOSTS[index]
    p = subprocess.run(['ssh', *ssh_options(),
                        'root@' + host, 'python3', '-', str(index)],
                       input=remote_script, capture_output=True, timeout=180)
    pathlib.Path('trace-bundle-host' + str(index) + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Inspect bundle log for host ' + str(index)
    evidence = json.loads(p.stdout)
    local = downloads / ('host' + str(index) + '.tar.gz')
    p = subprocess.run(['scp', *ssh_options(),
                        'root@' + host + ':' + evidence['archive'],
                        local.relative_to(pathlib.Path.cwd()).as_posix()],
                       capture_output=True, timeout=180)
    assert p.returncode == 0
    digest = hashlib.sha256()
    with local.open('rb') as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b''):
            digest.update(chunk)
    assert local.stat().st_size == evidence['bytes'] and digest.hexdigest() == evidence['sha256']
    with tarfile.open(local, 'r:gz') as archive:
        manifest_name = 'manifests/host' + str(index) + '.json'
        manifest = json.load(archive.extractfile(manifest_name))
        assert manifest['revision'] == 'bb044335ad4ca2133c1858523a624f8e5f2792ff'
        assert manifest['host_index'] == index and len(manifest['files']) == 150
        expected = {entry['file']: entry for entry in manifest['files']}
        assert len(expected) == 150
        assert set(archive.getnames()) == set(expected) | {manifest_name}
        for member in archive.getmembers():
            name = pathlib.PurePosixPath(member.name)
            assert member.isfile() and not name.is_absolute() and '..' not in name.parts
            data = archive.extractfile(member).read()
            if member.name in expected:
                entry = expected[member.name]
                assert len(data) == entry['bytes'] and hashlib.sha256(data).hexdigest() == entry['sha256']
            path = destination.joinpath(*name.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as output:
                output.write(data)
    return evidence


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(collect, range(2)))
cases = []
for bs in (32, 64, 128):
    directory = destination / ('bs' + str(bs))
    traces = list(directory.glob('rank*/dispatch.last.trace.json'))
    assert len(traces) == 32
    assert {path.parent.name for path in traces} == {'rank' + str(rank) for rank in range(32)}
    assert len(list(directory.glob('rank*/clock-models.json'))) == 32
    assert len(list(directory.glob('rank*/core-total-records.json'))) == 32
    cases.append({'bs': bs, 'ranks': 32, 'traces': 32, 'trace_round': 39})
summary = {'passed': True, 'local_directory': str(destination.resolve()), 'traces': 96,
           'verified_data_files': 300, 'cases': cases, 'archives': results,
           'scope': 'traces and clock/core timing metadata remain green-local; no NPU launch'}
(destination / 'collection.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
print(json.dumps({'passed':True,'local_directory':summary['local_directory'],'traces':96,'verified_data_files':300},separators=(',',':')))
