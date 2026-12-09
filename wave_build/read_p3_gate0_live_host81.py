"""Read-only current .81 Gate0 preparation and device-case status."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import datetime,json,time
from pathlib import Path
base=Path('/root/deepep-build-validation/ep16-wave-p3-gate0-b9eaad1-host81-bs256-v1')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),root_exists=base.exists(),cases={})
f=base/'profile/prepare-receipt.json'
if f.is_file():
 p=json.loads(f.read_text());r['profile_prepare']={k:p.get(k) for k in ['status','phase','error_type','checks']};r['profile_prepare']['updated_seconds_ago']=round(time.time()-f.stat().st_mtime,1)
for label in ['plain','profile']:
 root=base/label;f=root/'benchmark-receipt.json'
 if not f.is_file():r['cases'][label]=dict(status='NOT_STARTED');continue
 p=json.loads(f.read_text());v={k:p.get(k) for k in ['status','phase','device_launch','active','error_type']};v['updated_seconds_ago']=round(time.time()-f.stat().st_mtime,1)
 if p.get('active'):v['process_exists']=Path('/proc/'+str(p['active']['pid'])).exists()
 v['results']=[dict(case=k,slow_mean_us=x.get('slow_mean_us'),slow_p99_us=x.get('slow_p99_us'),clock_quality=x.get('clock_quality')) for k,x in p.get('results',{}).items()]
 v['failures']=[dict(case=k,error=(x.get('first_errors') or [''])[0][:220]) for k,x in p.get('runs',{}).items() if x.get('exit_code')!=0]
 v['profile_files']=len(list((root/'results/reduce8-mem-w32-o6').glob('rank-*/bs-256-wave-p3-gate0-profile.json')))
 r['cases'][label]=v
f=base/'profile/stage-profile-summary.json'
if f.is_file():
 p=json.loads(f.read_text());r['summary']={k:p.get(k) for k in ['plain_slow_mean_us','instrumented_slow_mean_us','instrumented_to_plain_ratio','median_max_core_duration_us','median_core_entry_span_us','median_core_clock_envelope_us']}
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('gate0-live.stdout.log').write_text(q.stdout);Path('gate0-live.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Gate0 live-state read failed; preserve query output'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
