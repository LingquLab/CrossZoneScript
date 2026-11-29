"""Classify the exact NPU0 processes reported by the failed preflight, read-only."""
import concurrent.futures
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options


REMOTE = r'''
import json,os,pathlib,subprocess,sys
pid=int(sys.argv[1]); process=pathlib.Path('/proc')/str(pid)
result={'pid':pid,'exists':process.exists()}
if process.exists():
 try:
  executable=os.readlink(process/'exe')
  args=(process/'cmdline').read_bytes().split(b'\0')
  roots=['/root/deepep-rdma-'+r for r in ['8b56c85ab0ec','188f69e36031','2ae055f02cf0','94bfba5abf65']]
  matches=[root for root in roots if executable.startswith(root+'/')]
  result['ours']=bool(matches); result['exe']=pathlib.Path(executable).name
  if matches:
   result['candidate']=matches[0].rsplit('-',1)[-1]
   result['case_arg']=any(b'dispatch-deepep-rdma-bs32-02-host' in arg for arg in args)
  state=next((line.split(':',1)[1].strip().split()[0] for line in (process/'status').read_text().splitlines() if line.startswith('State:')),None)
  result['state']=state
 except (OSError,ProcessLookupError):result['raced']=True
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
result['idle']=p.returncode==0 and 'No process in device.' in p.stdout
print(json.dumps(result))
'''


def read(item):
    host, pid = item
    completed = subprocess.run(
        ['ssh', *ssh_options(), 'root@' + host, 'python3', '-', str(pid)],
        input=REMOTE.encode(), capture_output=True, timeout=30)
    assert completed.returncode == 0, 'Process ownership query failed; no termination attempted'
    return json.loads(completed.stdout)


result = {'selected': is_selected_green()}
if result['selected']:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['hosts'] = list(pool.map(read, [('90.90.93.86', 1189062), ('90.90.93.83', 1292475)]))
    pathlib.Path('ep32-busy-owner.json').write_text(json.dumps(result))
output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
assert len(output.encode()) <= 500
print(output)
