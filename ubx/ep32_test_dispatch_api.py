"""Launch both controllers once; each controller owns and cleans up its workers."""
import concurrent.futures
import json
import os
import pathlib
import subprocess
from ssh_login import ssh_options

REVISION = 'b776d5d27f4fd394860e0aa2c8a238d2ae2b8fbe'
ROOT = '/root/deepep-rdma-' + REVISION[:12]
HOSTS = ['90.90.93.86', '90.90.93.83']
NICS = [
    [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7],
    [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7],
]
# Qualified by all 256 device/NIC bootstrap MR registrations, not PCI proximity.
MEASURED, PROFILE = 50, 'none'
BUILD_DIRECTORY, CAPTURE_VIEW = 'build', False
LABEL_PREFIX, CASE_SUFFIX, PORT_BASE = 'dispatch-deepep-rdma-bs', '02', 29300


def run(index, bs, label, port):
    host = HOSTS[index]
    cfg = {'root': ROOT, 'revision': REVISION, 'index': index, 'coordinator': HOSTS[0],
           'bs': bs, 'measured': MEASURED, 'profile': PROFILE,
           'label': label + '-host' + str(index), 'port': port,
           'build_directory': BUILD_DIRECTORY, 'capture_view': CAPTURE_VIEW,
           'nics': ['hrn5_' + str(n) for n in NICS[index]]}
    config = pathlib.Path('ep32-case-bs' + str(bs) + '-' + str(index) + '.json')
    config.write_text(json.dumps(cfg), encoding='utf-8')
    entry = pathlib.Path(__file__).with_name('ep32_remote_dispatch_api_case.py')
    for local, remote in [(entry, 'run_case.py'), (config, 'case.json')]:
        source = pathlib.Path(os.path.relpath(local.resolve(), pathlib.Path.cwd())).as_posix()
        p = subprocess.run(['scp', *ssh_options(), source,
            'root@' + host + ':' + ROOT + '/' + remote], capture_output=True, timeout=40)
        assert p.returncode == 0, 'Operational helper SCP failed'
    script = '''set -e
task_root="$1"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export LD_LIBRARY_PATH="$task_root/$3/experiments/ubx_dispatch:${LD_LIBRARY_PATH:-}"
export TILEXR_RDMA_GID_INDEX="$2"
exec python3 "$task_root/run_case.py" "$task_root/case.json"
'''
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host,
        'bash', '-s', '--', ROOT, str([1, 2][index]), BUILD_DIRECTORY], input=script.encode('utf-8'), capture_output=True, timeout=340)
    pathlib.Path('ep32-case-bs' + str(bs) + '-' + str(index) + '-ssh.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Remote case failed on ' + host
    return json.loads(p.stdout.decode('utf-8').strip().splitlines()[-1])


def main():
    suite = []
    for case_index, bs in enumerate((32, 64, 128)):
        label, port = LABEL_PREFIX + str(bs) + '-' + CASE_SUFFIX, PORT_BASE + 600 * case_index
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, index, bs, label, port) for index in range(2)]
            results = [future.result() for future in futures]
        assert all(r['passed'] for r in results)
        assert results[0]['artifacts'] == results[1]['artifacts'], 'Different binaries across the two hosts'
        suite.append({'bs': bs, 'hosts': results})
        pathlib.Path('ep32-deepep-rdma-validation-summary.json').write_text(json.dumps(suite), encoding='utf-8')
    print(json.dumps({'revision': REVISION, 'ep_size': 32, 'device_rdma_api': 'deep_ep::rdma', 'host_resources': 'native_verbs', 'passed': True, 'cases': suite}))


if __name__ == '__main__':
    main()
