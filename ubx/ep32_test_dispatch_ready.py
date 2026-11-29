"""Wait for stable EP32 resource availability, then run the smoke test once."""
import concurrent.futures
import json
import pathlib
import runpy
import subprocess
import time

from ep32_run_bounded_phase import REVISION, receipt_path
from ssh_login import ssh_options

api_receipt = receipt_path('api_retry') if receipt_path('api_retry').exists() else receipt_path('api')
api = json.loads(api_receipt.read_text())
assert api['revision'] == REVISION and api['passed'], 'Pinned single/SGL hardware probe has not passed'
inventory = json.loads(pathlib.Path(__file__).with_name('ep32_dispatch_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == list(range(16))
hosts = [entry['host'] for entry in inventory['environments']]
assert hosts == ['90.90.93.86', '90.90.93.83']
remote = r'''
import json,subprocess,sys
idle=True
for device in sys.argv[1:]:
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',device],capture_output=True,text=True,timeout=2)
  idle=idle and p.returncode==0 and 'No process in device.' in p.stdout
 except subprocess.TimeoutExpired:idle=False
print(json.dumps({'idle':bool(idle)}))
'''


def idle(host):
    try:
        shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
        shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
        p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s', '--',
                            *map(str, inventory['defaults']['devices'])],
                           input=shell.encode(), capture_output=True, timeout=40)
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
pathlib.Path('ep32-smoke-idle-observations.json').write_text(json.dumps(observations))
assert stable == 2, 'EP32 devices did not become stably idle within the bounded wait; no kernel launched'
case_entry = globals().get('CASE_ENTRY', 'ep32_test_dispatch_once.py')
assert case_entry in ('ep32_test_dispatch_once.py', 'ep32_test_dispatch_production_cases.py')
runpy.run_path(str(pathlib.Path(__file__).with_name(case_entry)), run_name='__main__')
