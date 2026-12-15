"""Move a waiting campaign to the fully prepared global scheduler; never stop a running case."""
import ast
import json
from pathlib import Path
import prepare_global_retry_20261215 as setup
from prepare import jump

_tree=ast.parse((Path(__file__).parent/'campaign_server.py').read_text())
CLEANUP=next(ast.literal_eval(n.value) for n in _tree.body if isinstance(n,ast.Assign)
             and any(isinstance(t,ast.Name) and t.id=='EMERGENCY_CLEANUP' for t in n.targets))

def handoff_source():
 return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,os,pathlib,signal,subprocess,time
root=pathlib.Path(NEW_ROOT);old=pathlib.Path(OLD_ROOT)
ready=json.loads((root/'offline-state.json').read_text());receipt=json.loads((old/'two-hour-campaign-once.json').read_text())
assert ready['pass_'] and ready['deadline_utc']==receipt['deadline_utc']
deadline=datetime.fromisoformat(receipt['deadline_utc'])
assert not (root/'benchmark-state.json').exists() and not (root/'handoff-once.json').exists(),'Inspect prior handoff before replay'
def controllers():
 rows=[]
 for p in pathlib.Path('/proc').iterdir():
  if not p.name.isdecimal():continue
  try:
   args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
   if str(old/'runtime/campaign_server.py') in args:rows.append(int(p.name))
  except OSError:pass
 return rows
end=time.monotonic()+680
while True:
 assert datetime.now(timezone.utc)<deadline,'Original deadline reached before handoff'
 assert time.monotonic()<end,'A running case did not reach a safe handoff point; left it running'
 pids=controllers();assert len(pids)<=1
 fd=None
 try:
  if pids:
   fd=os.pidfd_open(pids[0]);assert pids[0] in controllers()
   signal.pidfd_send_signal(fd,signal.SIGSTOP)
  state=json.loads((old/'benchmark-state.json').read_text());active=state.get('active_case',{})
  assert state['commits']==ready['commits'] and state['world']==64
  certificate=root/'cache-repair-certificate.json';repaired_cache=False
  if certificate.is_file():
   cert=json.loads(certificate.read_text())
   repaired_cache=(cert.get('prior_run_id')==active.get('run_id') and cert.get('blocked_exit_code')==78
    and cert.get('verified_rank_count')==64 and cert.get('source_modified') is False
    and cert.get('native_cache_key_check')=='PASS' and cert.get('archive_sha256')==ready.get('cache_repair_archive_sha256')
    and ready.get('cache_repair_verified_hosts',0)>=8
    and cert.get('native_sha256')=='1f88ebeb21e2378f4425bf86eb8ca325e39d45ba7b988d31deb518506fdceda4'
    and (active.get('classification') or {}).get('kernel_launch_requested') is False)
  terminal=active.get('stage') in ('complete','failed_or_incomplete')
  waiting=not active.get('run_signal_at_utc') and not active.get('test_started')
  if not waiting and not terminal:
   signal.pidfd_send_signal(fd,signal.SIGCONT);os.close(fd);fd=None;time.sleep(1);continue
  if state.get('stage')=='stopped_non_resource_failure' and not repaired_cache:raise AssertionError('Existing campaign has a non-resource fault; inspect it before continuing')
  if terminal and active.get('run_signal_at_utc') and not active.get('pass_'):
   kind=active.get('classification') or {}
   assert (kind.get('kind')=='resource_conflict' and not kind.get('errors')) or repaired_cache,'Do not continue past an unclassified or unrepaired running-case fault'
  with (root/'handoff-once.json').open('x') as stream:json.dump(dict(previous_root=str(old),run_id=active.get('run_id'),deadline_utc=receipt['deadline_utc']),stream)
  if fd is not None:
   signal.pidfd_send_signal(fd,signal.SIGTERM);signal.pidfd_send_signal(fd,signal.SIGCONT)
   until=time.monotonic()+8
   while controllers() and time.monotonic()<until:time.sleep(.1)
   if controllers():signal.pidfd_send_signal(fd,signal.SIGKILL)
  break
 finally:
  if fd is not None:
   try:signal.pidfd_send_signal(fd,signal.SIGCONT)
   except ProcessLookupError:pass
   os.close(fd)
run=active.get('run_id');hosts=state.get('selected_hosts',[]);assert run and len(hosts)==8
cleanup=CLEANUP_CODE.replace('RUNTIME_ROOT',repr(str(old/'runtime'))).replace('RUN_ID',repr(run))
def one(host):
 p=subprocess.run(['ssh','-T','-p',str(PORTS_VALUE[host]),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=cleanup,capture_output=True,text=True,timeout=25)
 assert p.returncode==0,p.stderr[-800:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,hosts))
assert all(not n['active_task_processes'] for n in nodes),'Old task cleanup incomplete; do not start replacement'
seed={k:state[k] for k in ['commits','world','completed_bs','cases','campaign_deadline_utc']};seed['continued_from']=str(old)
if active.get('pass_') and any(c.get('run_id')==run and c.get('validated_rank_count')==64 for c in seed['cases']):
 seed['completed_bs']=sorted(set(seed['completed_bs'])|{active['bs']})
with (root/'continuation-seed.json').open('x') as stream:json.dump(seed,stream,indent=2)
state.update(stage='superseded_by_global128_scheduler',replacement_root=str(root),handoff_cleanup=nodes)
temp=old/'benchmark-state.tmp';temp.write_text(json.dumps(state,indent=2));temp.replace(old/'benchmark-state.json')
print(json.dumps(dict(stage='safe_handoff_complete',deadline_utc=receipt['deadline_utc'],completed_bs=seed['completed_bs'],cleanup=nodes)))
'''.replace('NEW_ROOT',repr(setup.cfg.ROOT)).replace('OLD_ROOT',repr(setup.PREVIOUS_ROOT)).replace('CLEANUP_CODE',repr(CLEANUP)).replace('PORTS_VALUE',repr({h:22 for h in ['7.248.102.'+str(n) for n in range(57,69)]}))

def main():
 result=jump(handoff_source(),720)
 (setup.prepare.WORK/'handoff-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 import run
 result=jump(run.source(),7400)
 (setup.prepare.WORK/'mixed-campaign-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
 return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
