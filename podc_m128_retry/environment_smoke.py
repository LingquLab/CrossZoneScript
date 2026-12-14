"""Reuse the previously passing m128 harness for one 64P BS256 environment check."""
import ast,contextlib,io,json
from pathlib import Path
import prepare

REMOTE=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import fcntl,json,sys
ROOT=Path(ROOT_VALUE);sys.path.insert(0,str(ROOT))
import controller
COMMIT='409f609c672d16b368ea97001daa91b7e8c94012'
controller.RESOURCE_WAIT_SECONDS=1800

def clean():
 source=CLEAN_VALUE
 def one(host):return dict(host=host,**controller.ssh(host,source,25))
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,controller.HOSTS))
 assert all(not r['active_task_processes'] for r in rows),'Own m128 task processes still active'
 return rows

def main():
 with open('/tmp/podc-m128-environment-smoke-948612e9.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  deployment=json.loads((ROOT/'deployment-state.json').read_text());assert deployment['pass_'] and deployment['commits']=={'m128':COMMIT}
  run=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-m128-bs256-environment-smoke'
  state=dict(stage='waiting_resources',pass_=False,commit=COMMIT,world=64,bs=256,run_id=run,resource_wait_timeout_seconds=1800,resource_poll_interval_seconds=10,source_modified=False,runtime_jit_compilation=False,dispatch_urma=False,combine_urma=True,combine_version='v0',warmups=50,iterations=50)
  path=ROOT/(run+'-state.json')
  def save():state['observed_at_utc']=datetime.now(timezone.utc).isoformat();path.write_text(json.dumps(state,indent=2));(ROOT/'environment-smoke-state.json').write_text(json.dumps(state,indent=2))
  save()
  try:
   clean();clients,polls=controller.acquire(['m128','256','baseline',run,'37911']);state.update(stage='running',test_started=True,resource_poll_count=len(polls));save()
   def wait(proc):
    stdout,stderr=proc.communicate(timeout=675);return dict(exit_code=proc.returncode)
   with ThreadPoolExecutor(max_workers=8) as pool:exits=list(pool.map(wait,clients))
   with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(lambda item:controller.collect(item[1],item[0],run),enumerate(controller.HOSTS)))
   for node,host,result in zip(nodes,controller.HOSTS,exits):node.update(host=host,exit_code=result['exit_code'])
   records=ROOT/(run+'-records.json');records.write_text(json.dumps(nodes,indent=2));state['rank_records']=str(records)
   state['rank_count']=sum(len(n['rows']) for n in nodes)
   state['failed_ranks']=[dict(rank=r['rank'],stage=r['stage'],error_type=r.get('error_type'),error=r.get('error')) for n in nodes for r in n['rows'] if not r.get('pass_')][:4]
   assert all(e['exit_code']==0 for e in exits),'Worker failure; retain logs and records'
   result=controller.summarize([r for n in nodes for r in n['rows']],'m128',256,'baseline');result.update(run_id=run,node_logs=[n['log'] for n in nodes]);state.update(stage='environment_case_passed',pass_=True,case=result)
  except Exception as exc:state.update(stage='environment_case_failed_or_incomplete',error_type=type(exc).__name__,error=str(exc)[-1400:])
  try:
   state['cleanup']=clean();snapshot=controller.occupancy();state['postflight']=dict(summary=snapshot['summary'],partial_ownership=snapshot.get('partial_ownership',[]),resources_reserved=False)
  except Exception as exc:state.update(stage='cleanup_unconfirmed',pass_=False,cleanup_error=str(exc)[-800:])
  save();export=json.loads(json.dumps(state))
  if 'case' in export:export['case'].pop('round_max_us',None)
  print(json.dumps(export));return 0 if state['pass_'] else 1

raise SystemExit(main())
'''
CLEAN=r'''import json,pathlib
root=pathlib.Path(ROOT_VALUE);rows=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  argv=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/n) in argv for n in ['worker.py','launch.py','lease.py']):rows.append(dict(pid=int(p.name)))
 except OSError:pass
print(json.dumps(dict(active_task_processes=rows)))
'''


def remote_source():
 source=REMOTE.replace('CLEAN_VALUE',repr(CLEAN.replace('ROOT_VALUE',repr(prepare.ROOT)))).replace('ROOT_VALUE',repr(prepare.ROOT))
 ast.parse(source);return source


def main():
 with contextlib.redirect_stdout(io.StringIO()) as capture:code=prepare.main()
 preparation=json.loads(capture.getvalue())
 if code:print(json.dumps(dict(stage='offline_verification_failed',pass_=False,preparation=preparation)));return code
 source='import subprocess,json\np=subprocess.run(["python3","-B","-"],input='+repr(remote_source())+',capture_output=True,text=True,timeout=2700)\nassert p.stdout.strip(),"No m128 smoke summary: "+p.stderr[-1200:]\nprint(json.dumps(json.loads(p.stdout)))'
 result=prepare.jump(source,2740);(prepare.WORK/'environment-smoke-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0 if result.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
