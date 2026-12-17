"""Resume a controller that stopped before any device attempt; preserve prior evidence."""
import argparse,json,time
from pathlib import Path
from control import Control,save

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={}
 prior=Path.cwd()/'runs/gpd-run1/1/execution/execution.json'
 receipt=json.loads(prior.read_text());assert receipt['status']=='EXITED' and receipt['exit_code']==1
 control=Control();state=control.directory
 assert not list(state.glob('attempt-*-started.json')),'Existing test effects must be inspected before resuming'
 assert not (state/'candidate-result.json').exists()
 prepared=json.loads((state/'cache-preparation-result.json').read_text())
 assert prepared['status']=='PASS' and len(prepared['hosts'])==8
 assert all(row['result']['both_runtime_jit_entries_ready'] for row in prepared['hosts'])
 checks=0
 while time.time()<control.goal['deadline_epoch']:
  checks+=1
  try:
   confirmed=control.owned_processes(label=f'resume-{checks:03d}-owned')
   break
  except AssertionError:
   save(state/'status.json',dict(status='WAITING_FOR_OWNED_EXIT_PROOF',checks=checks,deadline_epoch=control.goal['deadline_epoch']))
   time.sleep(max(0,min(60,control.goal['deadline_epoch']-time.time())))
 else:
  print(json.dumps(dict(status='GOAL_EXPIRED',new_test_launches_disabled=True)));return
 save(state/'controller-prelaunch-recovery.json',dict(status='RESUMING',prior_controller='gpd-run1',
      prior_exit=receipt['exit_code'],no_attempt_was_started=True,all_owned_workers_exited=True,
      confirmed_exit_utc=confirmed,deadline_epoch=control.goal['deadline_epoch'],npu_workload_replayed=False))
 # Files and reference fixtures are checked on CPU again; no rebuild or HCCL probe.
 control.prepare()
 control.run()

if __name__=='__main__':main()
