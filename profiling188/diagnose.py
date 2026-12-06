"""Read saved profile failure without replaying any build or device command."""
import json
from pathlib import Path
import subprocess
from build_combine_host81 import find_ssh, HOST

out={'read_only':True,'device_launch':False,'bridge_evidence':[]}
sid='b563aca5-0ce4-4be7-b332-a335815c49c0'
roots=[]
for start in (Path.cwd(),Path(__file__).resolve().parent):
 for p in (start,*start.parents):
  if p.name==sid and p not in roots:roots.append(p)
for root in roots:
 task=root/'runs'/'ep16-profile-mask14'
 if not task.is_dir():continue
 for f in task.rglob('*'):
  if not f.is_file() or 'stdout' not in f.name.lower():continue
  if f.stat().st_size>20000:continue
  try:
   lines=f.read_text(encoding='utf-8-sig').splitlines()
   for line in lines[-3:]:
    try:d=json.loads(line)
    except ValueError:continue
    if isinstance(d,dict):out['bridge_evidence'].append({k:d[k] for k in ('status','stage','error','detail') if k in d})
  except OSError:pass
remote=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host188-v1')
runs=sorted(root.glob('stage-profile-mask14-*'))
o={'root_exists':root.is_dir(),'run_count':len(runs)}
if runs:
 run=runs[-1];o['run']=run.name
 p=run/'receipt.json'
 if p.is_file():
  d=json.loads(p.read_text());o['receipt']={k:d[k] for k in ('status','error','pre','post','device_launch','device_exit_code','owned_pgid') if k in d}
 p=run/'device.log'
 if p.is_file():
  lines=p.read_text(errors='replace').splitlines()
  candidates=[(i,l) for i,l in enumerate(lines) if re.search(r'error:|AssertionError|RuntimeError|TypeError|ValueError|KeyError|Traceback',l)]
  o['first_errors']=[{'line':i+1,'text':l[:260]} for i,l in candidates[:6]]
  o['log_lines']=len(lines)
print(json.dumps(o,ensure_ascii=True,separators=(',',':')))
'''
try:
 p=subprocess.run([*find_ssh(HOST),'python3 -'],input=remote,capture_output=True,text=True,timeout=90)
 Path('profile-diagnostic.saved-stdout.txt').write_text(p.stdout)
 Path('profile-diagnostic.saved-stderr.txt').write_text(p.stderr)
 assert p.returncode==0,'Read-only remote diagnosis failed'
 out['remote']=json.loads(p.stdout)
except Exception as exc:out['remote_error']=type(exc).__name__+': '+str(exc)[-120:]
text=json.dumps(out,ensure_ascii=True,separators=(',',':'))
assert len(text.encode())<3100
assert out['bridge_evidence'] or 'remote' in out,'No evidence collected'
print(text)
