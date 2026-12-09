"""Read P3 SDK-switch build and screening receipts only."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,time
from pathlib import Path
def read(p):
 if not p.exists():return {}
 for attempt in range(3):
  try:return json.loads(p.read_text())
  except json.JSONDecodeError:
   if attempt==2:return dict(status='RECEIPT_WRITE_IN_PROGRESS')
   time.sleep(.2)
build=Path('/root/deepep-build-validation/ep16-wave-sdk-put-48f0d65-host84-build-v1')
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p3-sdk-put-48f0d65-v1')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,build_exists=build.exists(),measurement_exists=root.exists(),cases=[])
d=read(build/'prepare-receipt.json');r['build']={k:d.get(k) for k in ('status','phase','revision','error_type','checks')}
p=build/(str(d.get('phase'))+'.log')
if p.exists():r['build_log']=dict(bytes=p.stat().st_size,updated_seconds_ago=round(time.time()-p.stat().st_mtime,1))
d=read(root/'step1-receipt.json');r['screen']={k:d.get(k) for k in ('status','phase','error_type','sampled_isolation_pass')}
for bs in (256,512):
 for mode,fm in (('reduce8','mem'),('4x4','urma')):
  name=f'bs{bs}-{mode}-{fm}-w32-o6';p=root/name/'benchmark-receipt.json';d=read(p)
  if not d:continue
  a=d.get('active');c=dict(case=name,status=d.get('status'),active=a,process_observation=d.get('process_observation',{}))
  if a and a.get('pid'):c['process_exists']=Path('/proc/'+str(a['pid'])).exists()
  c['results']={k:{f:v.get(f) for f in ('slow_mean_us','slow_p99_us','clock_quality')} for k,v in d.get('results',{}).items()}
  c['correctness']={k:{f:v.get(f) for f in ('status','ranks')} for k,v in d.get('correctness',{}).items()}
  c['failures']=[dict(case=k,exit_code=v.get('exit_code'),errors=v.get('first_errors',[])[:2]) for k,v in d.get('runs',{}).items() if v.get('exit_code') not in (None,0)]
  r['cases'].append(c)
r['completed']=sum(c['status']=='PASS' for c in r['cases']);r['planned']=4
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=6000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('p3-sdk-live.stderr.log').write_text(q.stderr)
if q.returncode:raise AssertionError('Read-only state query failed: '+q.stderr[-1200:])
json.loads(q.stdout);print(q.stdout.strip())
