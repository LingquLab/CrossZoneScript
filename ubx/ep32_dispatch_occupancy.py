"""Read serial per-device occupancy for the EP32 inventory; no workload changes."""
import concurrent.futures
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
inventory = json.loads(pathlib.Path(__file__).with_name('ep32_dispatch_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == list(range(16))
assert [entry['host'] for entry in inventory['environments']] == ['90.90.93.86', '90.90.93.83']
remote = r'''
import json,re,subprocess,sys
result={'idle':0,'busy':[],'unknown':[]}
for device in map(int,sys.argv[1:]):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
  if p.returncode!=0:result['unknown'].append(device)
  elif re.search(r'Process id\s*:',p.stdout):result['busy'].append(device)
  elif 'No process in device.' in p.stdout:result['idle']+=1
  else:result['unknown'].append(device)
 except subprocess.TimeoutExpired:result['unknown'].append(device)
print(json.dumps(result,separators=(',',':')))
'''


def read(entry):
    host = entry['host']
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'python3', '-',
                        *map(str, inventory['defaults']['devices'])],
                       input=remote.encode(), capture_output=True, timeout=270)
    pathlib.Path('ep32-dispatch-occupancy-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Read-only EP32 occupancy query failed'
    return {'host': host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(read, inventory['environments']))
output = json.dumps({'hosts': results}, separators=(',', ':'))
assert len(output.encode()) <= 450
pathlib.Path('ep32-dispatch-occupancy.json').write_text(output)
print(output)
