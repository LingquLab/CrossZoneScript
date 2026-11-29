"""Prepare immutable SHMEM sources/dependency on green and build an isolated SDK."""
import concurrent.futures
import json
import pathlib
import subprocess
import tempfile

REVISION = 'b41a8fa560b03ddfd9001052cd6002c6a28de809'
JSON_REVISION = '9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03'
ROOT = '/root/deepep-shmem-' + REVISION[:12]
workspace = pathlib.Path(tempfile.mkdtemp(prefix='ep32-shmem-sdk-', dir='.')).resolve()
log = workspace / 'download.log'
archives = []
for label, url, branch, revision in [
    ('shmem', 'https://gitcode.com/cann/shmem.git', 'release/v1.8.0', REVISION),
    ('json', 'https://github.com/nlohmann/json.git', 'v3.11.3', JSON_REVISION)]:
    repository = workspace / label
    commands = [
        ['git', '-c', 'http.sslVerify=false', 'clone', '--no-checkout', '--single-branch',
         '--branch', branch, url, str(repository)],
        ['git', '-c', 'http.sslVerify=false', '-C', str(repository), 'fetch', 'origin', revision]]
    for command in commands:
        with log.open('ab') as output:
            subprocess.run(command, stdout=output, stderr=output, check=True, timeout=180)
    actual = subprocess.check_output(['git', '-C', str(repository), 'rev-parse', revision + '^{commit}'], text=True).strip()
    assert actual == revision
    archive = workspace / (label + '.tar.gz')
    with log.open('ab') as output:
        subprocess.run(['git', '-C', str(repository), 'archive', '--format=tar.gz',
                        '-o', str(archive), revision], stdout=output, stderr=output, check=True, timeout=180)
    archives.append(archive)

BUILD = '''set -e
task_root="$1"
exec >"$task_root/setup.log" 2>&1
mkdir -p "$task_root/source/3rdparty/json"
tar -xzf "$task_root/shmem.tar.gz" -C "$task_root/source"
tar -xzf "$task_root/json.tar.gz" -C "$task_root/source/3rdparty/json"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S "$task_root/source" -B "$task_root/build" -DCMAKE_BUILD_TYPE=Release -DSOC_TYPE=Ascend950 -DACLSHMEM_RDMA_SUPPORT=ON -DACLSHMEM_RDMA_BACKEND=HNS_1825 -DACLSHMEMI_HNS_1825_PI_ON_CHIP=1 -DUSE_UNIT_TEST=OFF -DUSE_EXAMPLES=OFF -DBUILD_PYTHON=OFF >"$task_root/configure.log" 2>&1
cmake --build "$task_root/build" -j4 >"$task_root/build.log" 2>&1
cmake --install "$task_root/build" >"$task_root/install.log" 2>&1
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
                       capture_output=True, timeout=900)
    return {'host': host, 'root': ROOT, 'sdk': ROOT + '/source/install/shmem',
            'build_exit': p.returncode, 'diagnostic': p.stderr.decode(errors='replace')[:300]}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(deploy, ['90.90.93.86', '90.90.93.83']))
pathlib.Path('ep32-shmem-sdk-build.json').write_text(json.dumps(results), encoding='utf-8')
print(json.dumps({'revision': REVISION, 'json_revision': JSON_REVISION,
                  'rdma_backend': 'HNS_1825', 'pi_on_chip': 1, 'hosts': results}))
assert all(result['build_exit'] == 0 for result in results)
