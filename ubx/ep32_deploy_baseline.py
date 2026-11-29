"""Fetch fixed original operator/runtime sources on green and compile on both hosts."""
import concurrent.futures
import json
import pathlib
import subprocess
import tempfile

OPERATOR = '8d22660c1e216a343ccab76f7b38221c47e6302a'
RUNTIME = '0797410beab1da40800611affc9c512cd42525ba'
ROOT = '/root/tilexr-ep32-' + OPERATOR[:12]
workspace = pathlib.Path(tempfile.mkdtemp(prefix='ep32-original-', dir='.')).resolve()
log = workspace / 'fetch.log'


def command(argv):
    with log.open('ab') as output:
        subprocess.run(argv, stdout=output, stderr=output, check=True, timeout=180)


repo = workspace / 'TileXR'
command(['git', '-c', 'http.sslVerify=false', 'clone', '--no-checkout', '--single-branch',
         '--branch', 'UBX-dispatch-rdma-dual-landing', 'https://github.com/LingquLab/TileXR.git', str(repo)])
archives = []
for label, revision, paths in [('operator', OPERATOR, ['dispatch/dispatch-release']),
                               ('runtime', RUNTIME, [])]:
    command(['git', '-c', 'http.sslVerify=false', '-C', str(repo), 'fetch', 'origin', revision])
    actual = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', revision + '^{commit}'], text=True).strip()
    assert actual == revision
    archive = workspace / (label + '.tar.gz')
    command(['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(archive), revision, *paths])
    archives.append(archive)
for label, url, revision in [
    ('spdlog', 'https://github.com/gabime/spdlog.git', 'd5275e3343c4dca4feb9fa772199181509f2a657'),
    ('picojson', 'https://github.com/kazuho/picojson.git', '25fc213cca61ea22b3c2e4db8def9927562ba5f7')]:
    dependency = workspace / label
    command(['git', '-c', 'http.sslVerify=false', 'clone', '--no-checkout', url, str(dependency)])
    archive = workspace / (label + '.tar.gz')
    command(['git', '-C', str(dependency), 'archive', '--format=tar.gz', '-o', str(archive), revision])
    archives.append(archive)

BUILD = '''set -e
task_root="$1"
exec >"$task_root/setup.log" 2>&1
mkdir -p "$task_root/source" "$task_root/runtime/3rdparty/spdlog" "$task_root/runtime/3rdparty/picojson" "$task_root/install/lib"
tar -xzf "$task_root/operator.tar.gz" -C "$task_root/source"
tar -xzf "$task_root/runtime.tar.gz" -C "$task_root/runtime"
tar -xzf "$task_root/spdlog.tar.gz" -C "$task_root/runtime/3rdparty/spdlog"
tar -xzf "$task_root/picojson.tar.gz" -C "$task_root/runtime/3rdparty/picojson"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S "$task_root/runtime" -B "$task_root/runtime-build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_RDMA=ON -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver >"$task_root/runtime-configure.log" 2>&1
cmake --build "$task_root/runtime-build" --target tile-comm -j4 >"$task_root/runtime-build.log" 2>&1
cp "$task_root/runtime-build/src/comm/libtile-comm.so" "$task_root/install/lib/"
cmake -S "$task_root/source/dispatch/dispatch-release" -B "$task_root/build" -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_HARDWARE_TESTS=ON -DTILEXR_INSTALL="$task_root/install" >"$task_root/configure.log" 2>&1
cmake --build "$task_root/build" -j4 >"$task_root/build.log" 2>&1
'''


def deploy(host):
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host]
    p = subprocess.run(ssh + ['mkdir', '-p', ROOT], capture_output=True, timeout=25)
    assert p.returncode == 0
    for archive in archives:
        local = archive.relative_to(pathlib.Path.cwd()).as_posix()
        p = subprocess.run(['scp', '-o', 'BatchMode=yes', local, 'root@' + host + ':' + ROOT + '/'],
                           capture_output=True, timeout=120)
        assert p.returncode == 0
    p = subprocess.run(ssh + ['bash', '-s', '--', ROOT], input=BUILD.encode(),
                       capture_output=True, timeout=600)
    return {'host': host, 'root': ROOT, 'build_exit': p.returncode,
            'diagnostic': p.stderr.decode(errors='replace')[:300]}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(deploy, ['90.90.93.86', '90.90.93.83']))
pathlib.Path('ep32-original-build-summary.json').write_text(json.dumps(results), encoding='utf-8')
print(json.dumps({'operator': OPERATOR, 'runtime': RUNTIME, 'hosts': results}))
assert all(result['build_exit'] == 0 for result in results)
