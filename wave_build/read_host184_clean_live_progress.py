"""Read current build/test state of the single active .184 task, without replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import datetime,json,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1')
report=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.184',checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),builds={},cases={})
for label in ['p2','p3']:
 path=root/(label+'-build-clean-v1');receipt=path/'prepare-receipt.json'
 if not receipt.is_file():report['builds'][label]=dict(status='NOT_STARTED');continue
 p=json.loads(receipt.read_text());r={k:p.get(k) for k in ['status','phase','revision','error_type']};r['updated_seconds_ago']=round(time.time()-receipt.stat().st_mtime,1);r['checks']=[{k:c.get(k) for k in ['phase','exit_code','seconds']} for c in p.get('checks',[])]
 phase=p.get('phase');log=path/(str(phase)+'.log')
 if log.is_file():
  r['log_bytes']=log.stat().st_size;r['log_updated_seconds_ago']=round(time.time()-log.stat().st_mtime,1)
  # Read only a bounded tail; return concrete compiler errors, not bulk logs.
  with log.open('rb') as f:f.seek(max(0,log.stat().st_size-16384));lines=f.read().decode('utf-8',errors='replace').splitlines()
  errors=[s[:220] for s in lines if any(x in s for x in ['fatal error:','ld.lld: error:','RuntimeError:','AssertionError:','ImportError:'])]
  r['last_error']=errors[-1:] if errors else []
 report['builds'][label]=r
for label in ['p2','p3']:
 path=root/(label+'-case');receipt=path/'benchmark-receipt.json'
 if not receipt.is_file():report['cases'][label]=dict(status='NOT_STARTED');continue
 p=json.loads(receipt.read_text());r={k:p.get(k) for k in ['status','phase','device_launch','active','error_type']};r['completed']=len(p.get('results',{}));r['updated_seconds_ago']=round(time.time()-receipt.stat().st_mtime,1)
 a=p.get('active')
 if a:r['process_exists']=Path('/proc/'+str(a['pid'])).exists()
 r['results']=[dict(case=k,slow_mean_us=v.get('slow_mean_us'),slow_p99_us=v.get('slow_p99_us'),clock_quality=v.get('clock_quality')) for k,v in p.get('results',{}).items()]
 r['failures']=[dict(case=k,exit_code=v.get('exit_code'),error=(v.get('first_errors') or [''])[0][:220]) for k,v in p.get('runs',{}).items() if v.get('exit_code')!=0]
 report['cases'][label]=r
f=root/'ab-clean-receipt.json'
if f.is_file():
 p=json.loads(f.read_text());report['ab']={k:p.get(k) for k in ['status','phase','error_type']}
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('host184-live.stdout.log').write_text(q.stdout);Path('host184-live.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Live progress read failed; inspect query logs'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
