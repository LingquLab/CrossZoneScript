"""Bounded evidence after the failed topology verification; no replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
name='topology-restore.stderr.log'
task=Path(r'D:\code-project\harness\plugins\cross-zone-development\.state\b563aca5-0ce4-4be7-b332-a335815c49c0\runs\ep16-wave-topology-restore-resume-direct-host81\1')
candidates=[Path.cwd()/name,*[p/name for p in HERE.parents]]
if task.is_dir():candidates+=list(task.rglob(name))
errors=[]
for p in dict.fromkeys(candidates):
 if p.is_file():
  errors=[s[:650] for s in p.read_text(errors='replace').splitlines() if any(x in s for x in ['Error:', 'assert ', 'raise ', 'FileNotFoundError:'])][-10:]
  break
CODE=r'''
from pathlib import Path
import hashlib,json
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
paths=[Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-a4adfb1-host81-v1/topology-repair-1796652114145888159/hccl_rootinfo.candidate.json'),root/'rootinfo-fresh-verified.json',Path('/etc/hccl_rootinfo.json'),root/'topology-restore-receipt.json']
rows=[]
for p in paths:
 d=dict(path=str(p),exists=p.is_file())
 if p.is_file():
  data=p.read_bytes();d.update(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
  try:
   obj=json.loads(data);d.update(keys=list(obj)[:10],rank_count=obj.get('rank_count'))
  except (ValueError,TypeError):d['json_valid']=False
 rows.append(d)
b=json.loads((root/'benchmark-receipt.json').read_text())
print(json.dumps(dict(read_only=True,device_launch=False,files=rows,benchmark_status=b['status'],active=b.get('active')),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Topology saved-state query failed'
print(json.dumps(dict(read_only=True,device_launch=False,saved_errors=errors,remote=json.loads(q.stdout)),separators=(',',':')))
