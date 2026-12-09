"""Read Step1 v2 build/test receipt and process liveness; never replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json,os,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.84',root_exists=root.exists())
p=root/'baseline-build/prepare-receipt.json'
if p.is_file():
 d=json.loads(p.read_text());r['baseline_build']={k:d.get(k) for k in ['status','phase','error_type','revision']};r['baseline_build']['updated_seconds_ago']=round(time.time()-p.stat().st_mtime,1);r['baseline_build']['checks']=d.get('checks',[])
 log=root/'baseline-build'/((d.get('phase') or '')+'.log')
 if log.is_file():
  r['baseline_build']['log_bytes']=log.stat().st_size
  if d.get('status')=='FAIL':
   lines=log.read_text(errors='replace').splitlines();r['baseline_build']['errors']=[s[:300] for s in lines if any(x in s for x in ['CMake Error','fatal error:','ld.lld: error:','RuntimeError:','AssertionError:',': error:'])][:4]
p=root/'measurements-postreboot-screen-v1/step1-receipt.json'
if p.is_file():
 d=json.loads(p.read_text());r['step1']={k:d.get(k) for k in ['status','phase','sampled_isolation_pass','error_type']}
 r['cases']={}
 for name in ['baseline','reduce8-mem-w32-o6','4x4-urma-w32-o6','direct-urma-w256-o8']:
  f=root/'measurements-postreboot-screen-v1'/name/'benchmark-receipt.json'
  if not f.is_file():continue
  b=json.loads(f.read_text());v={k:b.get(k) for k in ['status','phase','active','device_launch','error_type','process_observation']};v['completed']=len(b.get('results',{}));v['updated_seconds_ago']=round(time.time()-f.stat().st_mtime,1)
  if b.get('active'):
   try:os.kill(int(b['active']['pid']),0);v['active']['process_exists']=True
   except ProcessLookupError:v['active']['process_exists']=False
  v['results']=[dict(case=k,mean_us=x.get('slow_mean_us'),p99_us=x.get('slow_p99_us'),ok=b.get('correctness',{}).get(k,{}).get('status')) for k,x in b.get('results',{}).items()]
  v['failures']=[dict(case=k,exit_code=x.get('exit_code'),error=(x.get('first_errors') or [None])[0]) for k,x in b.get('runs',{}).items() if x.get('exit_code') not in (0,None)]
  r['cases'][name]=v
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('postreboot-controls-live.stdout.log').write_text(q.stdout);Path('postreboot-controls-live.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Live read failed; inspect saved logs';assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
