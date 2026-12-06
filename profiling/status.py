"""Read-only recovery of the prior diagnostic build; no build or device launch."""
import json
from pathlib import Path
import subprocess
from build_combine_host81 import find_ssh, HOST, REMOTE_ROOT
REMOTE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host81-v1')
result={'read_only':True,'device_launch':False,'root_exists':root.is_dir()}
p=root/'build-result.json'
if p.is_file():
 d=json.loads(p.read_text());result['build']={k:d[k] for k in ('status','wheel_sha256','timings','error') if k in d}
result['wheel_count']=len(list((root/'wheels').glob('*.whl'))) if root.is_dir() else 0
count=0
for p in Path('/proc').glob('[0-9]*/cmdline'):
 try:
  raw=p.read_bytes()
  if str(root).encode() in raw:count+=1
 except (OSError,PermissionError):pass
result['processes_referencing_root']=count
print(json.dumps(result,ensure_ascii=True,separators=(',',':')))
'''
p=subprocess.run([*find_ssh(HOST),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=90)
Path('profile-status.saved-stdout.txt').write_text(p.stdout)
Path('profile-status.saved-stderr.txt').write_text(p.stderr)
assert p.returncode==0,'Read-only status failed; see saved local evidence'
report=json.loads(p.stdout)
# Record only filenames and terminal receipt fields for the previous Bridge task.
for parent in Path(__file__).resolve().parents:
 if parent.name=='b563aca5-0ce4-4be7-b332-a335815c49c0':
  candidates=[parent/'runs'/'ep16-combine-profile-build',parent/'tasks'/'ep16-combine-profile-build']
  receipts=[]
  for task in candidates:
   if task.is_dir():
    for f in list(task.rglob('*.json'))[:30]:
     if f.name not in ('receipt.json','result.json','execution.json'):continue
     try:
      d=json.loads(f.read_text(encoding='utf-8'))
      receipts.append({'file':str(f.relative_to(parent)),**{k:d[k] for k in ('status','exit_code','iteration','stage') if k in d}})
     except (OSError,ValueError):pass
  report['bridge_saved_receipts']=receipts
  break
s=json.dumps(report,ensure_ascii=True,separators=(',',':'))
assert len(s.encode())<3100
print(s)
