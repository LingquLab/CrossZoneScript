"""Read saved profiling progress only; never launch or replay tests."""
import runpy,subprocess,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,os,time
from pathlib import Path
def read_json(path):
 for attempt in range(3):
  try:return json.loads(path.read_text())
  except json.JSONDecodeError:
   if attempt==2:return dict(status='RECEIPT_WRITE_IN_PROGRESS')
   time.sleep(0.2)
root=Path('/root/deepep-build-validation/ep16-host84-p3-p4b-stage-profile-v2')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists(),cases=[])
p=root/'receipt.json'
if p.exists():
 d=read_json(p);r['task']={k:d.get(k) for k in ('status','phase','completed','planned','error_type','error')}
for parent in sorted(root.iterdir()) if root.exists() else []:
 if not parent.is_dir():continue
 for kind in ('plain','profile'):
  p=parent/kind/'benchmark-receipt.json'
  if not p.exists():continue
  d=read_json(p);a=d.get('active');item=dict(case=parent.name,kind=kind,status=d.get('status'),phase=d.get('phase'),active=a,results=d.get('results',{}),correctness=d.get('correctness',{}),process_observation=d.get('process_observation',{}))
  if a and a.get('pid'):item['process_exists']=Path('/proc/'+str(a['pid'])).exists()
  item['failed_runs']=[dict(case=k,exit_code=v.get('exit_code'),first_errors=v.get('first_errors',[])[:2]) for k,v in d.get('runs',{}).items() if v.get('exit_code') not in (None,0)]
  item['profile_files']=len(list((parent/kind/'results').glob('*/rank-*/bs-256-wave-p3-gate0-profile.json')))
  # Export only the kernel statistics needed for progress.
  item['results']={k:{f:v.get(f) for f in ('slow_mean_us','slow_p99_us','clock_quality')} for k,v in item['results'].items()}
  r['cases'].append(item)
 r.setdefault('stage_summaries',[]).append(dict(case=parent.name,exists=(parent/'stage-summary.json').exists()))
text=json.dumps(r,separators=(',',':'));
if len(text.encode())>6000:
 for item in r['cases']:
  item.pop('correctness',None);item.pop('process_observation',None)
 text=json.dumps(r,separators=(',',':'))
assert len(text.encode())<=6000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('profile-live.stderr.log').write_text(q.stderr)
if q.returncode:
 lines=q.stderr.splitlines()
 errors=[line[:350] for line in lines if any(key in line for key in ('Error:', 'Exception:', 'line ', 'Traceback'))][-8:]
 raise AssertionError('Read-only query failed: '+json.dumps(dict(exit_code=q.returncode,errors=errors)))
json.loads(q.stdout);print(q.stdout.strip())
