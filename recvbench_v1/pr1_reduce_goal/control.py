"""Prepare ahead, wait only for idle cards, and retry killed tests within a fixed deadline."""
import argparse,json,shlex,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control_common import Control as Common,ROOT,HOSTS,RUNC,PORTS


def save(path,value):
 temporary=path.with_suffix(path.suffix+'.tmp')
 temporary.write_text(json.dumps(value,indent=2),encoding='utf-8');temporary.replace(path)


def was_killed(row):
 # runc/SSH can return the shell's 128+signal status after the node
 # wrapper itself dies, leaving no node-result.json to classify it.
 return row.get('ssh_exit') in (137,143,-9,-15) or bool((row.get('result') or {}).get('externally_killed',False))


class Control(Common):
 def __init__(self):
  super().__init__()
  self.goal=json.loads((Path(__file__).parent/'goal.json').read_text())
  p=self.directory/'goal.json'
  if p.exists():assert json.loads(p.read_text())==self.goal,'The fixed goal deadline must not drift'
  else:save(p,self.goal)

 def prepare(self):
  files={'recvbench-pr1d-worker.py':self.worker.decode(),'recvbench-pr1d-node.py':self.node.decode()}
  # No torch/device imports. Validate the exact runtime and all baseline files before waiting for idle.
  code=r'''
import hashlib,json,sys
from pathlib import Path
r=Path(ROOT_PATH);bundle=json.loads(sys.stdin.buffer.read());goal=bundle['goal']
identity=json.loads((r/'build/result.json').read_text());assert identity['status']=='PASS' and identity['commit']==goal['commit']
assert identity['headers_sha256']==goal['headers_sha256'] and identity['host_extension_sha256']==goal['extension_sha256']
assert hashlib.sha256((r/'candidate/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').read_bytes()).hexdigest()==goal['extension_sha256']
owned=[]
paths={str(r/name) for name in ('recvbench-pr1-worker.py','recvbench-pr1-node.py','recvbench-pr1p-worker.py','recvbench-pr1p-node.py','recvbench-pr1d-worker.py','recvbench-pr1d-node.py')}
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:arguments=(p/'cmdline').read_bytes().split(bytes([0]))
 except OSError:continue
 if any(a.decode(errors='replace') in paths for a in arguments):owned.append(int(p.name))
assert not owned,('Owned task processes are still alive; never replay',owned)
checked=0
for rank in range(NODE*8,NODE*8+8):
 reference=Path('/tmp/pr3-recvbench-20261217-ep64-r2/reference-balanced-01')/f'rank{rank:04d}'
 complete=json.loads((reference/'complete.json').read_text());assert len(complete)==5 and all(x['status']=='PASS' for x in complete)
 for case in range(5):assert (reference/f'case-{case:02d}.pt').stat().st_size>0;checked+=1
for name,text in bundle['files'].items():
 p=r/name;raw=text.encode()
 if p.exists():assert p.read_bytes()==raw,('Existing task file differs',name)
 else:p.write_bytes(raw)
 compile(raw,name,'exec')
for name in ('tmp','torch-extensions','jit/candidate'):(r/name).mkdir(parents=True,exist_ok=True)
print(json.dumps(dict(status='PASS',node=NODE,reference_files=checked,worker_sha256=hashlib.sha256((r/'recvbench-pr1d-worker.py').read_bytes()).hexdigest(),npu_workload_started=False)))
'''.replace('ROOT_PATH',repr(ROOT))
  payload=json.dumps(dict(goal=self.goal,files=files)).encode()
  def one(node):return self.call(HOSTS[node],RUNC+shlex.quote(code.replace('NODE',str(node))),payload=payload,label='prepare',timeout=90)
  with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
  assert all(row['ssh_exit']==0 and row.get('result') and row['result'].get('status')=='PASS' and row['result']['worker_sha256']==self.worker_sha for row in rows),rows
  result=dict(status='PASS',commit=self.goal['commit'],hosts=rows,worker_sha256=self.worker_sha,npu_workload_started=False)
  save(self.directory/'prepare-result.json',result);print(json.dumps(dict(phase='prepare',**result)),flush=True)

 def available_ports(self):
  code=r'''
import json,socket
ports=[]
for pair in PORT_PAIRS:
 sockets=[];available=True
 try:
  for port in pair:
   s=socket.socket();sockets.append(s);s.bind(('0.0.0.0',port))
 except OSError:available=False
 finally:
  for s in sockets:s.close()
 ports.append(available)
print(json.dumps(dict(ports=ports)))
'''.replace('PORT_PAIRS',repr(PORTS))
  label=f'ports-{time.time_ns()}'
  with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(lambda host:self.call(host,RUNC+shlex.quote(code),label=label,timeout=30),HOSTS))
  save(self.directory/(label+'-result.json'),dict(utc=time.time(),hosts=rows))
  if not all(row['ssh_exit']==0 and row.get('result') for row in rows):
   return None
  return next((pair for i,pair in enumerate(PORTS) if all(row['result']['ports'][i] for row in rows)),None)

 def owned_processes(self,label='owned'):
  code=r'''
import json
from pathlib import Path
paths={ROOT_PATH+'/recvbench-pr1d-worker.py',ROOT_PATH+'/recvbench-pr1d-node.py'}
owned=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:a=(p/'cmdline').read_bytes().split(bytes([0]))
 except OSError:continue
 if any(x.decode(errors='replace') in paths for x in a):owned.append(int(p.name))
print(json.dumps(dict(owned=owned)))
'''.replace('ROOT_PATH',repr(ROOT))
  with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(lambda host:self.call(host,RUNC+shlex.quote(code),label=label,timeout=30),HOSTS))
  assert all(row['ssh_exit']==0 and row.get('result') and not row['result']['owned'] for row in rows),('Previous task processes not proven exited',rows)
  return time.time()

 def run(self):
  assert json.loads((self.directory/'prepare-result.json').read_text())['status']=='PASS'
  prior=self.directory/'candidate-result.json'
  if prior.exists() and json.loads(prior.read_text()).get('status')=='PASS':
   print(json.dumps(json.loads(prior.read_text())));return
  schedule_path=self.directory/'schedule.json'
  schedule=json.loads(schedule_path.read_text()) if schedule_path.exists() else dict(next_attempt=1,next_eligible_utc=0)
  history_path=self.directory/'candidate-occupancy.json'
  history=json.loads(history_path.read_text()) if history_path.exists() else []
  if history:time.sleep(min(60.,max(0.,history[-1]['utc']+60-time.time()),max(0.,self.goal['deadline_epoch']-time.time())))
  while time.time()<self.goal['deadline_epoch']:
   if time.time()<schedule['next_eligible_utc']:
    save(self.directory/'status.json',dict(status='KILL_COOLDOWN',next_eligible_utc=schedule['next_eligible_utc'],deadline_epoch=self.goal['deadline_epoch']))
    time.sleep(min(60.,schedule['next_eligible_utc']-time.time(),self.goal['deadline_epoch']-time.time()));continue
   begin=time.monotonic()
   ports=self.available_ports()
   observation=self.occupancy('occupancy-'+str(len(history)),not history)
   observation['resource_locks_used']=False;observation['control_ports_available']=ports is not None
   history.append(observation);save(history_path,history)
   if not observation['all_64_idle'] or ports is None:
    save(self.directory/'status.json',dict(status='WAITING_FOR_IDLE',checks=len(history),latest_utc=observation['utc'],deadline_epoch=self.goal['deadline_epoch']))
    time.sleep(max(0.,min(60.-(time.monotonic()-begin),self.goal['deadline_epoch']-time.time())));continue
   if time.time()>=self.goal['deadline_epoch']:break
   attempt=schedule['next_attempt'];started=self.directory/f'attempt-{attempt:03d}-started.json'
   assert not started.exists(),'Prior attempt effects unknown; inspect receipts instead of replay'
   proof=dict(attempt=attempt,run_name=f'run-candidate-reduce-{attempt:03d}',variant='candidate',utc=time.time(),ports=ports,
       all_64_idle_at_launch=True,resource_locks_used=False,worker_sha256=self.worker_sha,deadline_epoch=self.goal['deadline_epoch'],commit=self.goal['commit'])
   save(started,proof);save(self.directory/'status.json',dict(status='RUNNING',**proof))
   def launch(node):
    argv=['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','/opt/pr3/venv/bin/python3',ROOT+'/recvbench-pr1d-node.py',
       '--node',str(node),'--variant','candidate','--master-port',str(ports[0]),'--tilexr-port',str(ports[1]),'--worker-sha256',self.worker_sha,
       '--attempt',str(attempt),'--deadline',str(self.goal['deadline_epoch'])]
    return self.call(HOSTS[node],shlex.join(argv),label=f'attempt-{attempt:03d}-run',timeout=max(1.,min(1935.,self.goal['deadline_epoch']-time.time()+45.)))
   with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(launch,range(8)))
   success=all(row['ssh_exit']==0 and row.get('result') and row['result'].get('status')=='PASS' for row in rows)
   killed=any(was_killed(row) for row in rows)
   result=dict(proof,status='PASS' if success else 'FAIL',hosts=rows,finished_utc=time.time(),externally_killed=killed,
       launched=True,npu_workload_started=any((row.get('result') or {}).get('npu_workload_started',False) for row in rows),occupancy_checks=len(history))
   save(self.directory/f'attempt-{attempt:03d}-result.json',result);save(prior,result)
   confirmed_exit_utc=self.owned_processes(label=f'attempt-{attempt:03d}-owned')
   if success:
    save(self.directory/'status.json',dict(status='TEST_PASS_PENDING_ARCHIVE',attempt=attempt));print(json.dumps(result),flush=True);return
   schedule.update(next_attempt=attempt+1,next_eligible_utc=confirmed_exit_utc+self.goal['kill_cooldown_seconds'] if killed else 0)
   save(schedule_path,schedule)
   if time.time()>=self.goal['deadline_epoch']:break
   if killed:
    print(json.dumps(dict(status='KILLED_WAIT_15_MINUTES',attempt=attempt,next_eligible_utc=schedule['next_eligible_utc'],all_owned_workers_exited=True)),flush=True)
    continue
   errors=[dict(host=row['alias'],exit=row['ssh_exit'],stage=(row.get('result') or {}).get('status'),errors=(row.get('result') or {}).get('error_tail',row.get('error_tail',[]))) for row in rows if row['ssh_exit']!=0]
   raise RuntimeError(json.dumps(dict(phase='goal-testcase',attempt=attempt,failures=errors[:2])))
  result=dict(status='GOAL_EXPIRED',deadline_utc=self.goal['deadline_utc'],new_test_launches_disabled=True)
  save(self.directory/'status.json',result);print(json.dumps(result),flush=True)


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text())
 assert args.get('action') in ('prepare','prepare-run','run') and set(args)=={'action'}
 control=Control()
 if args['action'] in ('prepare','prepare-run'):control.prepare()
 if args['action'] in ('run','prepare-run'):control.run()
if __name__=='__main__':main()
