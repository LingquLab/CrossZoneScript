"""Read current NPU0 occupancy on the metadata probe host; never launch or terminate."""
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
inventory = json.loads(pathlib.Path(__file__).with_name('rdma_probe_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == [0]
host = inventory['environments'][0]['host']
assert host == '90.90.93.86'
remote = r'''
import json,os,pathlib,re,subprocess,sys
root='/root/deepep-rdma-'+sys.argv[1]
p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
pids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout))))
processes=[]
for pid in pids[:2]:
 item={'pid':pid}
 try:
  exe=os.readlink(pathlib.Path('/proc')/str(pid)/'exe')
  item['ours']=exe.startswith(root+'/')
  item['name']=pathlib.Path(exe).name[:50]
 except OSError:item['gone']=True
 processes.append(item)
result={'device':0,'query_exit':p.returncode,'idle':p.returncode==0 and 'No process in device.' in p.stdout and not pids,'process_count':len(pids),'processes':processes}
print(json.dumps(result,separators=(',',':')))
'''
completed = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'python3', '-', REVISION[:12]],
                           input=remote.encode(), capture_output=True, timeout=35)
pathlib.Path('ep32-metadata-occupancy.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Read-only occupancy query failed'
result = json.loads(completed.stdout)
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 400
print(output)
