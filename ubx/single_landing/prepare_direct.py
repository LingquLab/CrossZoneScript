"""Build the pinned candidate in fresh roots using previously validated dependencies."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision = cfg['revision']
families = {'9d830aaae91cd01362568bde982f418c77f686cc': 'localdirect',
            '8931082837817b6d0ff5c3b5a77b8e43cc465221': 'bitmap'}
family = families[revision]
namespace = Path('ep32-' + family + '-' + revision[:7]).resolve()
namespace.mkdir(exist_ok=True)
status = namespace / 'prepare-state.json'
assert not status.exists(), 'Inspect the existing preparation receipt before repeating'
prior = json.loads(Path('single-prepare-state.json').read_text(encoding='utf-8'))
assert prior['stage'] == 'build-finished'
assert set(prior['hosts']) == {'90.90.93.188', '90.90.93.79'}
assert all(row.get('exit') == 0 for row in prior['results'])
work = Path(tempfile.mkdtemp(prefix='source-', dir=namespace))
record = {'revision': revision, 'namespace': str(namespace), 'stage': 'fetch', 'hosts': {}}


def save():
    status.write_text(json.dumps(record), encoding='utf-8')


def command(label, argv, timeout, data=None):
    result = subprocess.run(argv, input=data, capture_output=True, timeout=timeout)
    (work / (label + '.stdout')).write_bytes(result.stdout)
    (work / (label + '.stderr')).write_bytes(result.stderr)
    assert result.returncode == 0, label + ' failed; inspect saved logs'
    return result.stdout


save()
try:
    repo = work / 'repo'
    command('init', ['git', 'init', str(repo)], 15)
    command('fetch', ['git', '-C', str(repo), '-c', 'http.sslVerify=false', 'fetch', '--depth=1',
                      'https://github.com/LingquLab/TileXR.git', revision], 150)
    assert command('sha', ['git', '-C', str(repo), 'rev-parse', 'FETCH_HEAD'], 15).decode().strip() == revision
    archive = work / 'operator.tar.gz'
    command('archive', ['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(archive),
                        revision, 'dispatch/dispatch-release'], 45)
    record['stage'] = 'deploy'
    save()
    for host in ('90.90.93.188', '90.90.93.79'):
        root = command(host + '-mkdir', ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                       'root@' + host, 'mktemp -d /root/ubx-ep32-' + family + '-' + revision[:7] + '.XXXXXXXX'], 20).decode().strip()
        assert root.startswith('/root/ubx-ep32-' + family + '-' + revision[:7] + '.')
        record['hosts'][host] = {'root': root, 'dependency_root': prior['hosts'][host]['root']}
        save()
        command(host + '-upload', ['scp', '-o', 'BatchMode=yes', str(archive), 'root@' + host + ':' + root + '/'], 90)
    record['stage'] = 'build'
    save()
    script = b'''set -eo pipefail
root=$1
deps=$2
cd "$root"
exec >operator-build.log 2>&1
test "$(cat "$deps/clock/.ubx-clock-revision")" = 3c7195b5fc8bc1584fcb05f891bc32d07e359dff
test -f "$deps/runtime-install/lib/libtile-comm.so" || test -f "$deps/runtime-install/lib64/libtile-comm.so"
for name in runtime-install clock clock-install; do ln -s "$deps/$name" "$name"; done
mkdir operator
tar -xzf operator.tar.gz -C operator
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S operator/dispatch/dispatch-release -B build -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_ASCEND=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$root/clock" -DUBX_CLOCK_TILEXR_INSTALL="$root/clock-install" -DTILEXR_INSTALL="$root/runtime-install"
cmake --build build -j4
'''

    def build(host):
        roots = record['hosts'][host]
        result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host,
                                 'bash -s -- ' + roots['root'] + ' ' + roots['dependency_root']],
                                input=script, capture_output=True, timeout=600)
        (work / (host + '-build.stdout')).write_bytes(result.stdout)
        (work / (host + '-build.stderr')).write_bytes(result.stderr)
        return {'host': host, 'root': roots['root'], 'exit': result.returncode}

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        record['results'] = list(pool.map(build, record['hosts']))
    assert all(row['exit'] == 0 for row in record['results']), 'Read operator-build.log before repeating'
    record['stage'] = 'build-finished'
    save()
    (namespace / 'single-active-state.json').write_text(json.dumps(record), encoding='utf-8')
    print(json.dumps(record, separators=(',', ':')))
except Exception as error:
    record.update(stage='FAILED', error=str(error))
    save()
    print(json.dumps(record, separators=(',', ':')))
    raise SystemExit(1)
