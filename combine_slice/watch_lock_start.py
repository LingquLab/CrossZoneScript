"""Read-only notification watcher: return on confirmed all-host locked NPU launch."""
import argparse,json,sys,time
from pathlib import Path
REMOTE=r'''
import json,pathlib
p=pathlib.Path('/tmp/combine-slice-e5b6781b-run')/(RUN+'.json')
cp=json.loads(p.read_text()) if p.exists() else {}
locks=cp.get('lock_acquisition',[])
print(json.dumps(dict(run_id=RUN,state=cp.get('state'),started_npu=cp.get('started_npu',False),locks_ready=len(locks)==8 and sorted(n.get('node') for n in locks)==list(range(8)) and all(n.get('lock_ready') for n in locks),lock_nodes=[n.get('node') for n in locks],job=cp.get('job',{}).get('id'),results_available=len(cp.get('results',[])))))
'''
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
 root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here));import run
 execution=root/'runs/combine-slice-lock-scan/1/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='54e353199787f25bc31ca090f2aa75952dfe5025'
 audit=root/'combine-slice-fresh-20261217-lock-scan-audit';deadline=time.monotonic()+5400;last={};seen=set()
 while time.monotonic()<deadline:
  driver=json.loads((execution/'execution.json').read_text())
  active=audit/'active.json'
  if active.exists():
   current=json.loads(active.read_text());seen.add(current['run_id'])
  for run_id in sorted(seen):
   last=run.invoke(args,'RUN='+repr(run_id)+'\n'+REMOTE,30)
   if last['started_npu'] and last['locks_ready']:
    result=dict(read_only=True,new_npu_work=False,notification='ALL_8_LOCKS_ACQUIRED_AND_NPU_STARTED',observation_epoch=time.time(),**last)
    (root/'combine-slice-lock-start-notification.json').write_text(json.dumps(result));print(json.dumps(result,separators=(',',':')));return
  if driver['status'] in ['EXITED','CANCELLED','TIMED_OUT','START_FAILED']:
   print(json.dumps(dict(read_only=True,new_npu_work=False,notification='DRIVER_TERMINAL_WITHOUT_CONFIRMED_LOCKED_LAUNCH',driver=driver,last_observation=last),separators=(',',':')));return
  time.sleep(5)
 print(json.dumps(dict(read_only=True,new_npu_work=False,notification='WATCH_BUDGET_ENDED',last_observation=last),separators=(',',':')))
if __name__=='__main__':main()
