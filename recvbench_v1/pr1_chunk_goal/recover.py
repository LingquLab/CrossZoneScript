"""Preserve the killed first attempt, confirm exit, cool down, then resume the goal."""
import argparse,hashlib,json,shlex,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control import Control,HOSTS,ROOT,RUNC,save,was_killed

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 assert json.loads(p.parse_args().args_file.read_text())=={'attempt':1}
 execution=json.loads((Path.cwd()/'runs/gpc-run1/1/execution/execution.json').read_text())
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
 if p.name=='progress.json':phases[json.loads(p.read_text()).get('stage','unknown')]+=1
started=r/'launch-started.json'
print(json.dumps(dict(run_exists=r.is_dir(),node_launch=json.loads(started.read_text()) if started.is_file() else None,phases=dict(phases),trace_json_files=len(list(r.glob('rank*/timer-trace-*/*_timer.json'))),files=files)))
'''.replace('ROOT_PATH',repr(ROOT))
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(code),label='attempt-001-failure-snapshot',timeout=90),HOSTS))
 assert all(row['ssh_exit']==0 and row.get('result') and row['result']['run_exists'] for row in rows),rows
 snapshot=state/'attempt-001-failure-snapshot.json'
 assert not snapshot.exists(),'Recovery already recorded: inspect saved schedule instead of resetting cooldown'
 save(snapshot,dict(original_result_sha256=hashlib.sha256(raw).hexdigest(),hosts=rows))
 confirmed=control.owned_processes(label='attempt-001-recovery-owned')
 schedule_path=state/'schedule.json';old=json.loads(schedule_path.read_text()) if schedule_path.exists() else None
 save(state/'attempt-001-prior-schedule.json',old)
 schedule=dict(next_attempt=2,next_eligible_utc=confirmed+control.goal['kill_cooldown_seconds'],confirmed_exit_utc=confirmed,reason='runc shell signal exit 137/143')
 save(schedule_path,schedule)
 save(state/'status.json',dict(status='KILL_COOLDOWN',**schedule,deadline_epoch=control.goal['deadline_epoch']))
 report=dict(status='KILL_COOLDOWN',attempt=1,original_result_preserved=True,all_owned_workers_exited=True,
     confirmed_exit_utc=confirmed,next_eligible_utc=schedule['next_eligible_utc'],cooldown_seconds=900,deadline_epoch=control.goal['deadline_epoch'],
     hosts=[dict(host=row['alias'],phases=row['result']['phases'],trace_json_files=row['result']['trace_json_files'],files_preserved=len(row['result']['files'])) for row in rows],npu_workload_replayed=False)
 save(state/'attempt-001-kill-recovery.json',report);print(json.dumps(report),flush=True)
 control.run()

if __name__=='__main__':main()
