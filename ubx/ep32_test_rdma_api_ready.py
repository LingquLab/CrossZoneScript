"""Wait boundedly for the two API-probe devices, then run the already-pinned test once."""
import concurrent.futures
import json
import pathlib
import runpy
import subprocess
import time

from ssh_login import ssh_options

inventory = json.loads(pathlib.Path(__file__).with_name('rdma_probe_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == [0]
hosts = [entry['host'] for entry in inventory['environments']]
assert hosts == ['90.90.93.86', '90.90.93.83']
remote = r'''
import json,subprocess
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=10)
print(json.dumps({'idle':p.returncode==0 and 'No process in device.' in p.stdout}))
'''


def idle(host):
    try:
        shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
        shell += "python3 - <<'PY'\n" + remote + '\nPY\n'
        p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s'],
                           input=shell.encode(), capture_output=True, timeout=20)
        return p.returncode == 0 and json.loads(p.stdout)['idle'] is True
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        return False


deadline = time.monotonic() + 120
stable = 0
observations = []
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    while time.monotonic() < deadline:
        states = list(pool.map(idle, hosts))
        observations.append({'offset_s':round(120-(deadline-time.monotonic()), 2),'idle':states})
        stable = stable + 1 if all(states) else 0
        if stable == 2:
            break
        time.sleep(min(5, max(0, deadline-time.monotonic())))
pathlib.Path('ep32-api-idle-observations.json').write_text(json.dumps(observations))
assert stable == 2, 'API devices did not become stably idle within the bounded wait; no kernel launched'
runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_test_rdma_api.py')), run_name='__main__')
