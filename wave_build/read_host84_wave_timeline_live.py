"""Read timeline preparation and execution receipts; no test replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-host84-wave-timeline-v1')
def read(p):
 if not p.exists():return {}
 for attempt in range(3):
  try:return json.loads(p.read_text())
  except json.JSONDecodeError:
   if attempt==2:return dict(status='RECEIPT_WRITE_IN_PROGRESS')
   time.sleep(.2)
r=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists(),cases=[])
d=read(root/'receipt.json');r['task']={k:d.get(k) for k in ('status','phase','completed','planned','error_type','error')}
for name in ('p3-4x4-urma','p4b-4x4-mem-f3'):
 p=root/name;prep=read(p/'profile/prepare-receipt.json')
 c=dict(case=name,prepare={k:prep.get(k) for k in ('status','phase','error_type','checks')},runs=[])
 for kind in ('plain','profile'):
  d=read(p/kind/'benchmark-receipt.json')
  if not d:continue
  a=d.get('active');entry=dict(kind=kind,status=d.get('status'),phase=d.get('phase'),active=a)
  if a and a.get('pid'):entry['process_exists']=Path('/proc/'+str(a['pid'])).exists()
  entry['results']={k:{f:v.get(f) for f in ('slow_mean_us','slow_p99_us','clock_quality')} for k,v in d.get('results',{}).items()}
  entry['failed_runs']=[dict(case=k,exit_code=v.get('exit_code'),errors=v.get('first_errors',[])[:2]) for k,v in d.get('runs',{}).items() if v.get('exit_code') not in (None,0)]
  entry['profile_files']=len(list((p/kind/'results').glob('*/rank-*/bs-256-wave-p3-gate0-profile.json')))
  c['runs'].append(entry)
 c['summary_exists']=(p/'stage-summary.json').exists();r['cases'].append(c)
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=6000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('timeline-live.stderr.log').write_text(q.stderr)
if q.returncode:raise AssertionError('Read-only status query failed: '+q.stderr[-1200:])
json.loads(q.stdout);print(q.stdout.strip())
