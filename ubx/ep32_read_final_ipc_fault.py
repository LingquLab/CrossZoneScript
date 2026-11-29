"""Read bounded runtime errors for the saved final-case IPC initialization failure."""
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);worker=root/'results/dispatch-deepep-rdma-bs32-02-host0/rank0/worker.log'
end=worker.stat().st_mtime; errors=[];files=0
paths=[]
for level in ('run','debug'):
 for path in (pathlib.Path('/root/ascend/log')/level/'plog').glob('plog-*.log'):
  if end-60<=path.stat().st_mtime<=end+30:paths.append(path)
for path in sorted(paths,key=lambda p:p.stat().st_mtime,reverse=True)[:64]:
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-1024*1024));lines=stream.read().decode(errors='replace').splitlines()
 if not any('ubx_dispatch_hardware_ep32' in line for line in lines):continue
 files+=1
 for line in lines:
  if '[ERROR]' not in line:continue
  if not any(word in line.lower() for word in ('peer','ipc','507899','drv','memory','memcpy','memset','malloc')):continue
  text=line.rsplit('>',1)[-1].strip() if '<errno:' in line else re.sub(r'^.*?\[[a-zA-Z_]+\.cc:\d+\]\d*\s*', '', line).strip()
  text=re.sub(r'\b\d{5,}\b','N',text)
  if text[:160] not in errors:errors.append(text[:160])
print(json.dumps({'runtime_logs':files,'errors':errors[:2]},separators=(',',':')))
'''
p = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-',
                    '/root/deepep-rdma-' + REVISION[:12]], input=remote.encode(), capture_output=True, timeout=45)
pathlib.Path('ep32-final-ipc-fault.log').write_bytes(p.stdout+p.stderr)
assert p.returncode == 0
output = json.dumps(json.loads(p.stdout),separators=(',',':'))
assert len(output.encode()) <= 450
print(output)
