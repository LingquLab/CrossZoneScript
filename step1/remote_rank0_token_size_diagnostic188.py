"""Read saved evidence only; never launch a kernel or signal processes."""
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-2130f90-host188-v1')
out=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists())
def read(path):
 try:return json.loads(path.read_text())
 except (FileNotFoundError,json.JSONDecodeError):return None
build=read(root/'build-result.json')
if build:out['build']={k:build[k] for k in ('status','wheel_sha256','error') if k in build}
runs=sorted(root.glob('rank0-token-size-pilot-*'))
out['run_count']=len(runs)
if runs:
 run=runs[-1];out['run']=run.name
 receipt=read(run/'receipt.json')
 if receipt:out['receipt']={k:receipt[k] for k in ('status','phase','device_exit_code','error','pre','post','completed_cases') if k in receipt}
 active=read(run/'active.json')
 if active:out['active']={'label':active.get('label'),'process_exists':Path('/proc/'+str(active.get('pgid',0))).exists()}
 pilot=read(run/'pilot.json')
 if pilot:out['pilot']={k:pilot[k] for k in ('status','failed_case','current_case') if k in pilot};out['completed_rows']=len(pilot.get('results',[]))
 log=run/'pilot.log'
 if log.exists():
  lines=log.read_text(errors='replace').splitlines();out['log_lines']=len(lines)
  interesting=[i for i,s in enumerate(lines) if 'Traceback (most recent call last)' in s]
  if interesting:
   excerpt=lines[interesting[0]:interesting[0]+22]
  else:excerpt=[s for s in lines if 'error:' in s or 'RuntimeError' in s][:8]
  out['first_exception']=[s[:250] for s in excerpt]
 clockfiles=sorted((run/'clock').glob('*/rank_*.json'))
 out['clock_files']=len(clockfiles)
 for file in clockfiles[:1]:
  d=read(file)
  if d:
   summary={k:d[k] for k in ('rank','phase','window','errors') if k in d}
   if 'admission' in d:summary['admission_errors']=[a.get('error') for a in d['admission'] if a.get('error')]
   if 'models' in d:summary['model_errors']=[a.get('error') for a in d['models'] if a.get('error')]
   out['clock_first']=summary
count=0
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:command=(proc/'cmdline').read_bytes()
 except (FileNotFoundError,ProcessLookupError,PermissionError):continue
 if str(root).encode() in command:count+=1
out['owned_root_processes']=count
text=json.dumps(out,ensure_ascii=True,separators=(',',':'))
if len(text.encode())>3800:
 out['first_exception']=out.get('first_exception',[])[:14]
 text=json.dumps(out,ensure_ascii=True,separators=(',',':'))
assert len(text.encode())<3800
print(text)
