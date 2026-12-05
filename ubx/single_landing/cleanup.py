"""Release NPU processes on the two explicitly authorized experiment hosts."""
import concurrent.futures
import json
from pathlib import Path
import subprocess

remote='''import concurrent.futures,json,os,re,signal,time,subprocess
from pathlib import Path
def probe(i):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
 if p.returncode or not re.search(r'NPU ID\\s*:\\s*'+str(i)+r'\\b',p.stdout):
  return {'device':i,'state':'unknown','pids':[]}
 pids=[int(x) for x in re.findall(r'Process id\\s*:\\s*(\\d+)',p.stdout)]
 return {'device':i,'state':'busy' if pids else 'idle' if 'No process in device.' in p.stdout else 'unknown','pids':pids}
def scan():
 with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool: return list(pool.map(probe,range(16)))
def identity(pid):
 try:
  p=Path('/proc')/str(pid)
  return (p/'stat').read_text().rsplit(')',1)[1].split()[19],os.readlink(p/'exe')
 except (FileNotFoundError,ProcessLookupError,PermissionError): return None
before=scan()
assert all(d['state']!='unknown' for d in before),'NPU occupancy is indeterminate'
identities={pid:identity(pid) for d in before for pid in d['pids']}
terminated=[];forced=[]
for pid,known in identities.items():
 if known is not None and identity(pid)==known:
  try: os.kill(pid,signal.SIGTERM);terminated.append(pid)
  except ProcessLookupError: pass
deadline=time.monotonic()+10
while any(known is not None and identity(pid)==known for pid,known in identities.items()) and time.monotonic()<deadline: time.sleep(.2)
for pid,known in identities.items():
 if known is not None and identity(pid)==known:
  try: os.kill(pid,signal.SIGKILL);forced.append(pid)
  except ProcessLookupError: pass
deadline=time.monotonic()+20
after=scan()
while any(d['state']!='idle' for d in after) and time.monotonic()<deadline:
 time.sleep(2);after=scan()
print(json.dumps({'before':before,'terminated':terminated,'forced':forced,'after':after},separators=(',',':')))
assert all(d['state']=='idle' for d in after),'NPU resources remain occupied or indeterminate'
'''
def cleanup(host):
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'python3 -'],input=remote.encode(),capture_output=True,timeout=65)
 result={'host':host,'exit':p.returncode,'evidence':json.loads(p.stdout) if p.stdout else {},'error':p.stderr.decode(errors='replace')[-400:]}
 return result
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(cleanup,('90.90.93.188','90.90.93.79')))
Path('single-cleanup-result.json').write_text(json.dumps(results),encoding='utf-8')
prior=Path('runs/ep32-single-stop-own-calibration/1/execution/execution.json')
print(json.dumps({'hosts':results,'earlier_stop_receipt':json.loads(prior.read_text()).get('status') if prior.is_file() else None},separators=(',',':')))
assert all(r['exit']==0 for r in results)
