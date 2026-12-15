"""Read-only status of the already submitted all-peer correctness run."""
import concurrent.futures,json,os,shlex,shutil,subprocess
from pathlib import Path
root=Path.cwd()/'sendfirst-correctness01'
result=root/'result.json'
summary=dict(launched=(root/'launch.json').exists(),finished=result.exists())
if result.exists():
 data=json.loads(result.read_text());summary.update(status=data['status'],revision=data['revision'],exits=data['exits'])
checks=list(root.glob('occupancy-*.json')) if root.exists() else []
if checks:
 latest=max(checks,key=lambda p:int(p.stem.split('-')[-1]));data=json.loads(latest.read_text())
 summary.update(occupancy_checks=len(checks),last_occupancy=[dict(alias=h['alias'],all_idle=h['all_idle']) for h in data])
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
ssh=str(native) if native.is_file() else shutil.which('ssh')
remote=r'''
import collections,json
from pathlib import Path
root=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01')
stages=collections.Counter();trials=collections.Counter();errors=[]
for p in (root/'torchrun-logs').rglob('stdout.log'):
 rows=[]
 for line in p.read_text(errors='replace').splitlines():
  try:row=json.loads(line)
  except ValueError:continue
  if isinstance(row,dict) and 'stage' in row:rows.append(row)
 if rows:
  last=rows[-1];stages[last['stage']]+=1
  if 'trial' in last:trials[str(last['trial'])]+=1
for p in (root/'torchrun-logs').rglob('stderr.log'):
 for line in p.read_text(errors='replace').splitlines():
  if any(t in line for t in ('RuntimeError:', 'AssertionError:', 'TimeoutError:')) and len(errors)<3:errors.append(line[:700])
def count(name):
 total=0
 for p in (root/'results').glob('rank*/'+name):
  try:total+=json.loads(p.read_text()).get('status')=='PASS'
  except ValueError:pass
 return total
node=root/'node-result.json'
print(json.dumps(dict(started=(root/'started.json').exists(),stages=stages,trials=trials,correctness_pass=count('correctness.json'),trace_pass=count('trace-validation.json'),node_result=json.loads(node.read_text()) if node.exists() else None,errors=errors)))
'''
def one(n):
 alias='ep64-'+str(n)
 try:
  p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10',alias,'docker exec deepep_test python3 -c '+shlex.quote(remote)],capture_output=True,text=True,timeout=30)
  rows=[x for x in p.stdout.splitlines() if x.startswith('{')]
  return dict(alias=alias,exit=p.returncode,data=json.loads(rows[-1]) if p.returncode==0 and rows else None)
 except (OSError,subprocess.TimeoutExpired,ValueError) as e:return dict(alias=alias,error=type(e).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:summary['hosts']=list(pool.map(one,range(57,65)))
print(json.dumps(summary))
