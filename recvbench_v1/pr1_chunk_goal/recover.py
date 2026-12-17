"""Preserve the killed first attempt, confirm exit, cool down, then resume the goal."""
import argparse,hashlib,json,shlex,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control import Control,HOSTS,ROOT,RUNC,save,was_killed

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={'attempt':1}
 for task in ('gpc-run1','gpc-run2'):
  path=Path.cwd()/'runs'/task/'1/execution/execution.json'
  if not path.is_file():continue
  execution=json.loads(path.read_text())
  assert execution['status']=='EXITED' and execution['exit_code']==1,'Prior controller must be terminal'
 control=Control();state=control.directory
 raw=(state/'attempt-001-result.json').read_bytes();prior=json.loads(raw)
 assert prior['attempt']==1 and prior['status']=='FAIL' and prior['commit']==control.goal['commit']
 assert len(prior['hosts'])==8 and any(was_killed(row) for row in prior['hosts'])
 assert not (state/'attempt-002-started.json').exists(),'Never replay an attempt with unknown effects'
 code=r'''
import hashlib,json
from collections import Counter
from pathlib import Path
r=Path(ROOT_PATH)/'run-candidate-chunk-001';phases=Counter();files=[]
for p in sorted(r.rglob('*')):
 if not p.is_file():continue
 assert not p.is_symlink()
 files.append(dict(path=p.relative_to(r).as_posix(),bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
 if p.name=='progress.json':
  try:phases[json.loads(p.read_text()).get('stage','unknown')]+=1
  except json.JSONDecodeError:phases['incomplete-progress-write']+=1
started=r/'launch-started.json'
logs={}
for name in ('torchrun.stdout','torchrun.stderr'):
 p=r/name
 if not p.is_file():continue
 text=p.read_text(errors='replace');selected=[s for s in text.splitlines() if any(k in s.lower() for k in ('timeout','traceback','507015','[error]','killed','sigkill'))]
 logs[name]=dict(bytes=p.stat().st_size,selected_count=len(selected),first=[s[:600] for s in selected[:3]],last=[s[:600] for s in selected[-2:]],device_failure_detected=any('507015' in s or ('MegaMoE' in s and 'timeout' in s) for s in text.splitlines()))
print(json.dumps(dict(run_exists=r.is_dir(),node_launch=json.loads(started.read_text()) if started.is_file() else None,phases=dict(phases),trace_json_files=len(list(r.glob('rank*/timer-trace-*/*_timer.json'))),files=files,logs=logs)))
'''.replace('ROOT_PATH',repr(ROOT))
 completed={};round_index=0
 while len(completed)<8 and time.time()<control.goal['deadline_epoch']:
  pending=[host for host in HOSTS if host not in completed]
  with ThreadPoolExecutor(max_workers=8) as pool:queried=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(code),label=f'attempt-001-recovery-snapshot-{round_index:03d}',timeout=90),pending))
  for row in queried:
   if row['ssh_exit']==0 and row.get('result') and row['result']['run_exists']:completed[row['alias']]=row
  if len(completed)<8:
   save(state/'status.json',dict(status='WAITING_FOR_EXIT_EVIDENCE',phase='saved-failure-receipts',unavailable_hosts=[host for host in HOSTS if host not in completed],deadline_epoch=control.goal['deadline_epoch']))
   time.sleep(max(0,min(60,control.goal['deadline_epoch']-time.time())));round_index+=1
 if len(completed)<8:
  print(json.dumps(dict(status='GOAL_EXPIRED',new_test_launches_disabled=True)));return
 rows=[completed[host] for host in HOSTS]
 snapshot=state/'attempt-001-failure-snapshot.json'
 assert not snapshot.exists(),'Recovery already recorded: inspect saved schedule instead of resetting cooldown'
 save(snapshot,dict(original_result_sha256=hashlib.sha256(raw).hexdigest(),hosts=rows))
 while time.time()<control.goal['deadline_epoch']:
  try:
   confirmed=control.owned_processes(label=f'attempt-001-recovery-owned-{round_index:03d}');break
  except AssertionError:
   save(state/'status.json',dict(status='WAITING_FOR_EXIT_EVIDENCE',phase='exact-owned-processes',deadline_epoch=control.goal['deadline_epoch']))
   time.sleep(max(0,min(60,control.goal['deadline_epoch']-time.time())));round_index+=1
 else:
  print(json.dumps(dict(status='GOAL_EXPIRED',new_test_launches_disabled=True)));return
 schedule_path=state/'schedule.json';old=json.loads(schedule_path.read_text()) if schedule_path.exists() else None
 save(state/'attempt-001-prior-schedule.json',old)
 schedule=dict(next_attempt=2,next_eligible_utc=confirmed+control.goal['kill_cooldown_seconds'],confirmed_exit_utc=confirmed,reason='runc shell signal exit 137/143')
 save(schedule_path,schedule)
 save(state/'status.json',dict(status='KILL_COOLDOWN',**schedule,deadline_epoch=control.goal['deadline_epoch']))
 report=dict(status='KILL_COOLDOWN',attempt=1,original_result_preserved=True,all_owned_workers_exited=True,
     confirmed_exit_utc=confirmed,next_eligible_utc=schedule['next_eligible_utc'],cooldown_seconds=900,deadline_epoch=control.goal['deadline_epoch'],
     hosts=[dict(host=row['alias'],node_launch=row['result']['node_launch'],phases=row['result']['phases'],trace_json_files=row['result']['trace_json_files'],files_preserved=len(row['result']['files']),logs={name:dict(bytes=log['bytes'],selected_count=log['selected_count'],first=[s[:350] for s in log['first'][:1]],device_failure_detected=log['device_failure_detected']) for name,log in row['result']['logs'].items()}) for row in rows],original_npu_started_field_is_inconclusive=True,npu_workload_replayed=False)
 save(state/'attempt-001-kill-recovery.json',report);print(json.dumps(report),flush=True)
 if any(log['device_failure_detected'] for row in rows for log in row['result']['logs'].values()):
  save(state/'status.json',dict(status='SAVED_DEVICE_ERROR_REQUIRES_DIAGNOSIS',**schedule,deadline_epoch=control.goal['deadline_epoch']))
  return
 control.run()

if __name__=='__main__':main()
