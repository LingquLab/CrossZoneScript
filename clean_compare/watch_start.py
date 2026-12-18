"""Read-only notification watcher: return on confirmed all-host locked NPU launch."""
import argparse,json,sys,time
from pathlib import Path
REMOTE=r'''
import json,pathlib
p=pathlib.Path('/tmp/small-bs-clean-e5b6781b-run')/(RUN+'.json')
cp=json.loads(p.read_text()) if p.exists() else {}
locks=cp.get('lock_acquisition',[])
print(json.dumps(dict(run_id=RUN,state=cp.get('state'),started_npu=cp.get('started_npu',False),locks_ready=len(locks)==8 and sorted(n.get('node') for n in locks)==list(range(8)) and all(n.get('lock_ready') for n in locks),lock_nodes=[n.get('node') for n in locks],job=cp.get('job',{}).get('id'),results_available=len(cp.get('results',[])))))
'''
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
 root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here.parent/'mega_env'));sys.path.insert(0,str(here));import run
 subject=args.get('subject_task','small-bs-clean-run');iteration=args.get('subject_iteration',1)
 assert subject in ['small-bs-clean-run','small-bs-clean-resume1'] and iteration==1
 expected=args.get('expected_commit','4f4c0852e3e0af8f6c3d5586d05780fa072b2f23')
 execution=root/'runs'/subject/str(iteration)/'execution'
 source=execution/'script-source.json';prepare_deadline=time.monotonic()+120
 while not source.exists():
  driver_path=execution/'execution.json'
  driver=json.loads(driver_path.read_text()) if driver_path.exists() else {}
  if driver.get('status') in ['EXITED','CANCELLED','TIMED_OUT','START_FAILED']:
   print(json.dumps(dict(read_only=True,new_npu_work=False,notification='DRIVER_TERMINAL_BEFORE_SOURCE_READY',driver=driver),separators=(',',':')));return
  if time.monotonic()>=prepare_deadline:
   print(json.dumps(dict(read_only=True,new_npu_work=False,notification='SOURCE_METADATA_NOT_READY',driver=driver),separators=(',',':')));return
  time.sleep(2)
 assert json.loads(source.read_text())['commit']==expected
 audit_name='small-bs-clean-20261218-resume1-audit' if subject=='small-bs-clean-resume1' else 'small-bs-clean-20261218-audit'
 audit=root/audit_name;deadline=time.monotonic()+5400;last={};seen=set()
 while time.monotonic()<deadline:
  driver=json.loads((execution/'execution.json').read_text())
  active=audit/'active.json'
  if active.exists():
   current=json.loads(active.read_text());seen.add(current['run_id'])
  for run_id in sorted(seen):
   last=run.invoke(args,'RUN='+repr(run_id)+'\n'+REMOTE,30)
   if last['started_npu'] and last['locks_ready']:
    result=dict(read_only=True,new_npu_work=False,notification='ALL_8_LOCKS_ACQUIRED_AND_NPU_STARTED',observation_epoch=time.time(),**last)
    (root/'small-bs-clean-start-notification.json').write_text(json.dumps(result));print(json.dumps(result,separators=(',',':')));return
  if driver['status'] in ['EXITED','CANCELLED','TIMED_OUT','START_FAILED']:
   print(json.dumps(dict(read_only=True,new_npu_work=False,notification='DRIVER_TERMINAL_WITHOUT_CONFIRMED_LOCKED_LAUNCH',driver=driver,last_observation=last),separators=(',',':')));return
  time.sleep(5)
 print(json.dumps(dict(read_only=True,new_npu_work=False,notification='WATCH_BUDGET_ENDED',last_observation=last),separators=(',',':')))
if __name__=='__main__':main()
