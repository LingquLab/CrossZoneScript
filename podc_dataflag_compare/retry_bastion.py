"""Bounded foreground attempts, persistent ledger, resource-only retries and stop on faults."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import fcntl,json,time
import controller
from failure_kind import classify
ROOT=Path(__file__).parent
from constants import COMMITS,RESOURCE_WAIT_SECONDS
PLAN=[('dataflag',256),('faststart',256),('faststart',512),('dataflag',512),('dataflag',1024),('faststart',1024)]
CHUNK_SECONDS=6300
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


def attempt(branch,bs,number):
 run=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+branch+'-bs'+str(bs)+'-attempt'+str(number)
 state['stage']='waiting_resources'
 record=dict(run_id=run,branch=branch,bs=bs,attempt=number,stage='waiting_resources',started_at_utc=datetime.now(timezone.utc).isoformat())
 state['active_run']=run;state['active_branch']=branch;state['active_bs']=bs;state['attempts'].append(record);save(state)
 try:
  clients,polls=controller.acquire([branch,str(bs),'baseline',run,str(36910+number)])
 except RuntimeError as exc:
  if f'Did not acquire all eight idle hosts within {RESOURCE_WAIT_SECONDS} seconds' not in str(exc):raise
  record.update(stage='resource_wait_timeout',retry=False,error=str(exc),cleanup=cleanup_evidence());state.update(stage='stopped_resource_wait_timeout',pass_=False,continue_required=False);save(state);return 'stop'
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
  case=controller.summarize([row for node in nodes for row in node['rows']],branch,bs,'baseline')
  case.update(run_id=run,resource_poll_count=len(polls),megamoe_kernel_completed_rank_count=64,node_logs=[n['log'] for n in nodes]);state['cases'].append(case)
  record['stage']='validated';save(state);return 'success'
 if verdict['retry']:save(state);return 'retry'
 state['stage']='stopped_'+verdict['kind']
 state['fault_logs']=dict(run_id=run,rank_records=str(ROOT/(run+'-records.json')),container_per_host_paths=dict(worker_logs=str(ROOT/'results'/run/'nodeN-worker.log'),rank_tracebacks=str(ROOT/'results'/run/'rankNNNN-error.txt'),device_logs=str(ROOT/'results'/run/'device-logs')),host_monitor_paths=str(ROOT/'results'/run/'host-nodeN-ownership-monitor.json'),classification=verdict)
 (ROOT/'fault-manifest.json').write_text(json.dumps(state['fault_logs'],indent=2));save(state);return 'stop'


def comparisons(cases):
 rows=[]
 for bs in [256,512,1024]:
  pair={c['branch']:c for c in cases if c['bs']==bs}
  if set(pair)!=set(COMMITS):continue
  baseline=pair['faststart']['metrics']['mean_us'];candidate=pair['dataflag']['metrics']['mean_us']
  rows.append(dict(bs=bs,faststart_mean_us=baseline,dataflag_mean_us=candidate,speedup=baseline/candidate,latency_reduction_percent=100*(1-candidate/baseline),run_ids={k:v['run_id'] for k,v in pair.items()},attribution='whole-branch comparison; geometry and scheduling also differ'))
 return rows


def main():
 global state
 with Path('/tmp/podc-dataflag64-948612e9-controller.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  previous=ROOT/'retry-state.json'
  state=json.loads(previous.read_text()) if previous.exists() else dict(stage='ready',pass_=False,commits=COMMITS,world=64,batch_sizes=[256,512,1024],source_modified=False,runtime_jit_compilation=False,dispatch_urma=True,combine_urma=True,combine_version='v0',default_fast_start=dict(pre_packets=8,send_cores=32,experts=1,chunks=1),num_experts=384,topk=6,hidden=5120,intermediate_hidden=2304,shared_experts=1,resource_wait_timeout_seconds=RESOURCE_WAIT_SECONDS,resource_poll_interval_seconds=10,retry_delay_seconds=RETRY_DELAY_SECONDS,cases=[],attempts=[],completed_kernel_rank_count=0)
  assert state['commits']==COMMITS and state['world']==64
  deployment=json.loads((ROOT/'deployment-state.json').read_text());assert deployment['pass_'] and deployment['commits']==COMMITS
  if state['stage']!='benchmark_complete' and not state['stage'].startswith('stopped_'):
   began=time.monotonic()
   try:
    cleanup_evidence()
    for branch,bs in PLAN:
     if any(case['branch']==branch and case['bs']==bs for case in state['cases']):continue
     while True:
      if CHUNK_SECONDS-(time.monotonic()-began)<2700:
       state.update(stage='retry_pending',pass_=False,continue_required=True);save(state);break
      decision=attempt(branch,bs,len(state['attempts'])+1)
      if decision=='success':break
      if decision=='stop':break
      state.update(stage='retry_delay',next_attempt_delay_seconds=RETRY_DELAY_SECONDS);save(state);time.sleep(RETRY_DELAY_SECONDS)
     if state['stage']=='retry_pending' or state['stage'].startswith('stopped_'):break
    if {(c['branch'],c['bs']) for c in state['cases']}==set(PLAN):state.update(stage='benchmark_complete',pass_=True,continue_required=False)
   except Exception as exc:state.update(stage='stopped_orchestration_failure',pass_=False,error_type=type(exc).__name__,error=str(exc)[-1800:],continue_required=False)
   try:
    state['cleanup']=cleanup_evidence();status=controller.occupancy();state['postflight']=dict(summary=status['summary'],partial_ownership=status.get('partial_ownership',[]),resources_reserved=False)
   except Exception as exc:state.update(stage='stopped_cleanup_unconfirmed',pass_=False,error_type=type(exc).__name__,error=str(exc)[-1400:],continue_required=False)
   state['comparisons']=comparisons(state['cases']);save(state)
  export=json.loads(json.dumps(state));export['attempt_count']=len(export['attempts']);export['attempts']=export['attempts'][-6:]
  for case in export['cases']:case.pop('round_max_us',None)
  payload=json.dumps(export);assert len(payload.encode())<58000
  print(payload);return 0 if state.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
