"""Bounded read-only triage of repeated prelaunch device initialization failures."""
import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
remote=Path(__file__).with_name('health.py').read_text()+r'''
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
result={'occupancy':check_cards_idle(),'clock_logs':[],'runtime_matches':[]}
clock=root/'formal-modes-a-4096-tail2/p12-mem-r2-bs512/repeat0-bs512/clock-calibration'
for path in sorted(clock.glob('local*.log')):
 lines=path.read_text(errors='replace').splitlines()
 result['clock_logs'].append({'name':path.name,'mtime':path.stat().st_mtime,'tail':[line[:600] for line in lines[-2:]]})
# Only inspect recently modified runtime files around this failed launch; return matching errors only.
if clock.exists():
 times=[p.stat().st_mtime for p in clock.glob('local*.log')]
 lower,upper=min(times)-120,max(times)+120
 candidates=[]
 for base in ['/root/ascend/log/debug/plog','/root/ascend/log/run/plog']:
  directory=pathlib.Path(base)
  if directory.exists():
   candidates.extend(p for p in directory.glob('*.log') if p.is_file() and lower<=p.stat().st_mtime<=upper)
 for path in sorted(candidates,key=lambda p:p.stat().st_mtime,reverse=True)[:24]:
  with path.open('rb') as f:
   f.seek(max(0,path.stat().st_size-262144));lines=f.read().decode('utf-8','replace').splitlines()
  hits=[line[:900] for line in lines if ('507033' in line or ('ERROR' in line and any(k in line.lower() for k in ['setdevice','set device','device open','deviceopen','context','drvdevopen','dev_open','retain','device is busy'])))]
  if hits:result['runtime_matches'].append({'name':path.name,'errors':hits[-4:]})
 result['runtime_matches']=result['runtime_matches'][:12]
 result['runtime_candidate_files']=len(candidates)
print(json.dumps(result))
'''
def probe(host):
 code=remote if host.endswith('.79') else Path(__file__).with_name('health.py').read_text()+'\nprint(json.dumps({"occupancy":check_cards_idle()}))\n'
 p=subprocess.run([*find_ssh(host),'python3 -'],input=code,text=True,capture_output=True,timeout=120)
 assert p.returncode==0,'Read-only runtime inspection failed'
 return {'host':host,**json.loads(p.stdout)}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 result=list(pool.map(probe,['90.90.93.79','90.90.93.188']))
print(json.dumps(result))
