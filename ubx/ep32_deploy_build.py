"""Fetch a published immutable candidate locally, SCP it, then compile on both servers."""
import concurrent.futures
import json
import pathlib
import subprocess
import tempfile

REVISION = '6863d3b1017e7870a10f69a937488ca13b5481fd'
HOSTS = ['90.90.93.86', '90.90.93.83']
REMOTE_ROOT = '/root/deepep-ep32-' + REVISION[:12]
root = pathlib.Path(tempfile.mkdtemp(prefix='ep32-candidate-', dir='.')).resolve()
candidate = root / 'source'
archive = root / 'source.tar.gz'
log = root / 'git.log'


def local(argv):
    with log.open('ab') as f:
        subprocess.run(argv, stdout=f, stderr=f, check=True, timeout=120)


# Command-local TLS bypass is authorized for green GitHub downloads through its
# internal proxy. No persistent Git or CA configuration is changed.
local(['git', '-c', 'http.sslVerify=false', 'clone', '--no-checkout', '--single-branch',
       '--branch', 'feat/ubx-ep32-native-dispatch', 'https://github.com/Choasp/DeepEP.git', str(candidate)])
actual = subprocess.check_output(['git', '-C', str(candidate), 'rev-parse', REVISION + '^{commit}'], text=True).strip()
assert actual == REVISION
local(['git', '-C', str(candidate), 'archive', '--format=tar.gz', '-o', str(archive), REVISION])

BUILD = '''set -e
task_root="$1"
mkdir -p "$task_root/source"
exec >"$task_root/setup.log" 2>&1
tar -xzf "$task_root/source.tar.gz" -C "$task_root/source"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S "$task_root/source" -B "$task_root/build" -DDEEPEP_BUILD_UBX_DISPATCH_ONLY=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver -DCMAKE_BUILD_TYPE=Release >"$task_root/configure.log" 2>&1
cmake --build "$task_root/build" -j4 >"$task_root/build.log" 2>&1
'''
topology_script = pathlib.Path(__file__).with_name('ep32_remote_topology.py').read_text()


def deploy(host):
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host]
    subprocess.run(ssh + ['mkdir', '-p', REMOTE_ROOT], capture_output=True, check=True, timeout=25)
    p = subprocess.run(['scp', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', archive.relative_to(pathlib.Path.cwd()).as_posix(),
        'root@' + host + ':' + REMOTE_ROOT + '/source.tar.gz'], capture_output=True, timeout=120)
    assert p.returncode == 0, 'SCP failed on ' + host
    p = subprocess.run(ssh + ['bash', '-s', '--', REMOTE_ROOT], input=BUILD.encode('utf-8'),
                       capture_output=True, timeout=420)
    topology = subprocess.run(ssh + ['python3', '-'], input=topology_script,
                             capture_output=True, text=True, timeout=90)
    result = {'host': host, 'revision': REVISION, 'remote_root': REMOTE_ROOT, 'build_exit': p.returncode,
              'topology_exit': topology.returncode, 'setup_diagnostic': p.stderr.decode('utf-8', errors='replace')[:1200]}
    if topology.returncode == 0:
        result['topology'] = json.loads(topology.stdout)
    if p.returncode != 0:
        result['build_error'] = 'Inspect remote configure.log/build.log; candidate was not launched'
    return result


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(deploy, HOSTS))
pathlib.Path('ep32-build-summary-' + REVISION[:12] + '.json').write_text(json.dumps(results), encoding='utf-8')
print(json.dumps({'download_tls': 'GitHub fetch only: command-local sslVerify=false', 'results': results}))
if not all(r['build_exit'] == 0 and r['topology_exit'] == 0 for r in results):
    raise SystemExit(1)
