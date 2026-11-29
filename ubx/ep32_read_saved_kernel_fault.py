"""Read bounded device exceptions from the saved 3ca6e03 dispatch failure window."""
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import json,pathlib,re
root=pathlib.Path('/root/deepep-rdma-3ca6e034ae01')
assert (root/'validation-owner').read_text().startswith('6280c6319e67')
worker=root/'results/dispatch-deepep-rdma-bs32-06-host0/rank0/worker.log'
end=worker.stat().st_mtime
paths=[]
for directory in ['run','debug']:
 for path in (pathlib.Path('/root/ascend/log')/directory/'plog').glob('plog-*.log'):
  if end-180<=path.stat().st_mtime<=end+30: paths.append(path)
paths=sorted(paths,key=lambda p:p.stat().st_mtime,reverse=True)[:80]
faults=[]; kernels=set(); files=set(); pcs=[]
for path in paths:
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-2*1024*1024))
  lines=stream.read().decode(errors='replace').splitlines()
 if not any('[ERROR]' in line and 'kernel_name=' in line and 'ubx_dispatch' in line for line in lines):continue
 for line in lines:
  if '[ERROR]' not in line:continue
  if 'kernel_name=' in line and 'ubx_dispatch' in line:
   match=re.search(r'kernel_name=([^,\s]+)',line)
   if match:kernels.add(match.group(1)[:60]); files.add(path.name)
  if 'PrintDavidCoreInfo' in line and 'errorStr:' in line:
   match=re.search(r'errorStr:\s*(.*)',line)
   if match and match.group(1)[:110] not in faults:faults.append(match.group(1)[:110])
   match=re.search(r'pc start:\s*(0x[0-9a-f]+), current:\s*(0x[0-9a-f]+)',line)
   if match and list(match.groups()) not in pcs:pcs.append(list(match.groups()))
result={'revision':'3ca6e034ae01','logs_scanned':len(paths),'kernel_logs':len(files),'kernels':sorted(kernels)[:1],'faults':faults[:2],'pc':pcs[:1]}
print(json.dumps(result,separators=(',',':')))
'''
completed = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-'],
                           input=remote.encode(), capture_output=True, timeout=45)
pathlib.Path('ep32-saved-3ca6e03-fault.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Saved kernel fault query failed; no launch attempted'
result = json.loads(completed.stdout)
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
