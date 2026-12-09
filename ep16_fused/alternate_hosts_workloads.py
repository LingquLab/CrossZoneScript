"""Identify active workload and reusable Python runtime on requested hosts."""
import concurrent.futures,json,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess
r={'read_only':True}
p=subprocess.run(['ps','-eo','pid,ppid,stat,etime,comm'],capture_output=True,text=True,timeout=10)
r['workloads']=[x.strip() for x in p.stdout.splitlines() if any(n in x for n in ('reduce_test','scatter_test','broadcast_test','python','mpirun','hydra'))][-35:]
r['runtime_receipts']=[]
base=pathlib.Path('/root/deepep-build-validation')
def select(d):
 if isinstance(d,dict):
  return {k:(v if isinstance(v,(str,int,float,bool)) else select(v)) for k,v in d.items() if k in ('runtimes','candidate','baseline','wave','python','source','revision','sdk','cann','status')}
 return None
for host in ('188','79'):
 for p in sorted(base.glob(f'ep16*host{host}*/prepare-receipt.json')):
  try:d=json.loads(p.read_text())
  except (OSError,ValueError):continue
  r['runtime_receipts'].append({'path':str(p),'fields':select(d)})
  if len(r['runtime_receipts'])>=12:break
r['runtime_paths']=[str(p) for p in base.glob('ep16*/*runtime/bin/python')][:25]
print(json.dumps(r,separators=(',',':')))
'''
def run(h):
 p=subprocess.run([*find_ssh(h),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=90)
 return {'host':h,'rc':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else p.stderr[-400:]}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(run,['90.90.93.188','90.90.93.79']))
print(json.dumps(r,separators=(',',':')))
