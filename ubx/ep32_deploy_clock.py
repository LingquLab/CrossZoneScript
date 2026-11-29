"""Build isolated pinned clock diagnostics and calibration helpers on both hosts."""
import concurrent.futures
import json
import pathlib
import subprocess
import tempfile

OPERATOR = '8d22660c1e216a343ccab76f7b38221c47e6302a'
RUNTIME = '3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
ROOT = '/root/ep32-clock-' + RUNTIME[:12]
workspace = pathlib.Path(tempfile.mkdtemp(prefix='ep32-clock-', dir='.')).resolve()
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
mkdir -p "$task_root/source" "$task_root/runtime/3rdparty/spdlog" "$task_root/runtime/3rdparty/picojson"
tar -xzf "$task_root/operator.tar.gz" -C "$task_root/source"
tar -xzf "$task_root/runtime.tar.gz" -C "$task_root/runtime"
tar -xzf "$task_root/spdlog.tar.gz" -C "$task_root/runtime/3rdparty/spdlog"
tar -xzf "$task_root/picojson.tar.gz" -C "$task_root/runtime/3rdparty/picojson"
printf '%s\n' '3c7195b5fc8bc1584fcb05f891bc32d07e359dff' >"$task_root/runtime/.ubx-clock-revision"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S "$task_root/runtime" -B "$task_root/runtime-build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950PR -DTILEXR_BUILD_RDMA=ON -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver -DCMAKE_INSTALL_PREFIX="$task_root/install" >"$task_root/runtime-configure.log" 2>&1
cmake --build "$task_root/runtime-build" --target tilexr-diagnostics -j4 >"$task_root/runtime-build.log" 2>&1
cmake --install "$task_root/runtime-build" >"$task_root/install.log" 2>&1
cmake -S "$task_root/source/dispatch/dispatch-release" -B "$task_root/tools" -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$task_root/runtime" -DUBX_CLOCK_TILEXR_INSTALL="$task_root/install" -DTILEXR_INSTALL="$task_root/install" >"$task_root/configure.log" 2>&1
cmake --build "$task_root/tools" --target ubx_clock_calibrate ubx_clock_wait_kernel -j4 >"$task_root/build.log" 2>&1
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
pathlib.Path('ep32-clock-build-summary.json').write_text(json.dumps(results), encoding='utf-8')
print(json.dumps({'operator': OPERATOR, 'runtime': RUNTIME, 'hosts': results}))
assert all(result['build_exit'] == 0 for result in results)
