"""Bounded foreground attempts, persistent ledger, resource-only retries and stop on faults."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import fcntl,json,time
import controller
from failure_kind import classify
ROOT=Path(__file__).parent
COMMIT='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
CHUNK_SECONDS=2400
RETRY_DELAY_SECONDS=30


def save(state):
 state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
 tmp=ROOT/'retry-state.tmp';tmp.write_text(json.dumps(state,indent=2));tmp.replace(ROOT/'retry-state.json')


def cleanup_evidence():
 source='''import json,pathlib
root=pathlib.Path(ROOT_VALUE);active=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').strip('\\0').split('\\0')
  if any(str(root/name) in argv for name in ['lease.py','launch.py','worker.py']):
   stat=(path/'stat').read_text();tail=stat[stat.rfind(')')+2:].split();active.append(dict(pid=int(path.name),ppid=int(tail[1]),start_ticks=int(tail[19])))
 except OSError:pass
print(json.dumps(dict(active_task_processes=active)))
'''.replace('ROOT_VALUE',repr(str(ROOT)))
 def one(host):return dict(host=host,**controller.ssh(host,source,25))
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,controller.HOSTS))
 assert all(not r['active_task_processes'] for r in rows),'Own processes still active; no retry'
 return rows


def attempt(bs,number):
 run=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-faststart-bs'+str(bs)+'-attempt'+str(number)
 state['stage']='waiting_resources'
 record=dict(run_id=run,bs=bs,attempt=number,stage='waiting_resources',started_at_utc=datetime.now(timezone.utc).isoformat())
 state['active_run']=run;state['active_bs']=bs;state['attempts'].append(record);save(state)
 try:
  clients,polls=controller.acquire(['faststart',str(bs),'baseline',run,str(35910+[256,512,1024].index(bs))])
 except RuntimeError as exc:
  if 'Did not acquire all eight idle hosts within 600 seconds' not in str(exc):raise
  record.update(stage='resource_wait_timeout',retry=True,error=str(exc),cleanup=cleanup_evidence());save(state);return 'retry'
 state['stage']='benchmark_running';record['stage']='running';save(state)
 def wait(proc):
  stdout,stderr=proc.communicate(timeout=675)
  return dict(exit_code=proc.returncode,markers=stdout.splitlines()[-2:],diagnostics=stderr.splitlines()[-2:])
 with ThreadPoolExecutor(max_workers=8) as pool:exits=list(pool.map(wait,clients))
 with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(lambda item:controller.collect(item[1],item[0],run),enumerate(controller.HOSTS)))
 for node,host,result in zip(nodes,controller.HOSTS,exits):node.update(host=host,exit_code=result['exit_code'])
 (ROOT/(run+'-records.json')).write_text(json.dumps(nodes,indent=2))
 record['cleanup']=cleanup_evidence();verdict=classify(nodes);record.update(stage=verdict['kind'],verdict=verdict,resource_poll_count=len(polls))
 state['completed_kernel_rank_count']=max(state.get('completed_kernel_rank_count',0),verdict['completed_kernel_rank_count'])
 if verdict['kind']=='completed':
  case=controller.summarize([row for node in nodes for row in node['rows']],'faststart',bs,'baseline')
  case.update(run_id=run,resource_poll_count=len(polls),faststart_kernel_completed_rank_count=64,node_logs=[n['log'] for n in nodes]);state['cases'].append(case)
  record['stage']='validated';save(state);return 'success'
 if verdict['retry']:save(state);return 'retry'
 state['stage']='stopped_'+verdict['kind']
 state['fault_logs']=dict(run_id=run,rank_records=str(ROOT/(run+'-records.json')),container_per_host_paths=dict(worker_logs=str(ROOT/'results'/run/'nodeN-worker.log'),rank_tracebacks=str(ROOT/'results'/run/'rankNNNN-error.txt'),device_logs=str(ROOT/'results'/run/'device-logs')),host_monitor_paths=str(ROOT/'results'/run/'host-nodeN-ownership-monitor.json'),classification=verdict)
 (ROOT/'fault-manifest.json').write_text(json.dumps(state['fault_logs'],indent=2));save(state);return 'stop'


def main():
 global state
 with (ROOT/'retry-controller.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  previous=ROOT/'retry-state.json'
  state=json.loads(previous.read_text()) if previous.exists() else dict(stage='ready',pass_=False,commit=COMMIT,world=64,batch_sizes=[256,512,1024],source_modified=False,runtime_jit_compilation=False,dispatch_urma=True,combine_urma=True,combine_version='v0',default_fast_start=dict(pre_packets=8,send_cores=32,experts=1,chunks=1),num_experts=384,topk=6,hidden=5120,intermediate_hidden=2304,shared_experts=1,resource_wait_timeout_seconds=600,resource_poll_interval_seconds=10,retry_delay_seconds=RETRY_DELAY_SECONDS,cases=[],attempts=[],completed_kernel_rank_count=0)
  assert state['commit']==COMMIT and state['world']==64
  deployment=json.loads((ROOT/'deployment-state.json').read_text());assert deployment['pass_'] and deployment['commits']=={'faststart':COMMIT}
  if state['stage']!='benchmark_complete' and not state['stage'].startswith('stopped_'):
   began=time.monotonic()
   try:
    cleanup_evidence()
    for bs in [256,512,1024]:
     if any(case['bs']==bs for case in state['cases']):continue
     while True:
      if CHUNK_SECONDS-(time.monotonic()-began)<1500:
       state.update(stage='retry_pending',pass_=False,continue_required=True);save(state);break
      decision=attempt(bs,len(state['attempts'])+1)
      if decision=='success':break
      if decision=='stop':break
      state.update(stage='retry_delay',next_attempt_delay_seconds=RETRY_DELAY_SECONDS);save(state);time.sleep(RETRY_DELAY_SECONDS)
     if state['stage']=='retry_pending' or state['stage'].startswith('stopped_'):break
    if {c['bs'] for c in state['cases']}=={256,512,1024}:state.update(stage='benchmark_complete',pass_=True,continue_required=False)
   except Exception as exc:state.update(stage='stopped_orchestration_failure',pass_=False,error_type=type(exc).__name__,error=str(exc)[-1800:],continue_required=False)
   try:
    state['cleanup']=cleanup_evidence();status=controller.occupancy();state['postflight']=dict(summary=status['summary'],partial_ownership=status.get('partial_ownership',[]),resources_reserved=False)
   except Exception as exc:state.update(stage='stopped_cleanup_unconfirmed',pass_=False,error_type=type(exc).__name__,error=str(exc)[-1400:],continue_required=False)
   save(state)
  export=json.loads(json.dumps(state));export['attempt_count']=len(export['attempts']);export['attempts']=export['attempts'][-6:]
  for case in export['cases']:case.pop('round_max_us',None)
  payload=json.dumps(export);assert len(payload.encode())<58000
  print(payload);return 0 if state.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
