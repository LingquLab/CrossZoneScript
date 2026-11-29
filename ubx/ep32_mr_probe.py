"""Upload a bounded API probe and preserve its evidence on the green workstation."""
import concurrent.futures
import json
import os
import pathlib
import subprocess


def run(host):
    root = '/root/deepep-ep32-6863d3b1017e'
    entry = pathlib.Path(__file__).with_name('ep32_remote_mr_probe.py')
    local = pathlib.Path(os.path.relpath(entry.resolve(), pathlib.Path.cwd())).as_posix()
    p = subprocess.run(['scp', '-o', 'BatchMode=yes', local,
                        'root@' + host + ':' + root + '/mr_probe.py'],
                       capture_output=True, timeout=40)
    assert p.returncode == 0
    command = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\npython3 ' + root + '/mr_probe.py\n'
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        'root@' + host, 'bash -s'], input=command.encode(),
                       capture_output=True, timeout=260)
    pathlib.Path('mr-probe-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Probe failed; inspect saved evidence for ' + host
    return {'host': host, 'evidence': json.loads(p.stdout.decode().splitlines()[-1])}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(run, ['90.90.93.86', '90.90.93.83']))
print(json.dumps({'purpose': 'isolate bootstrap MR/NIC compatibility, no communication launch',
                  'hosts': results}))
