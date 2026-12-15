"""Capture BS1024 baseline/parent/pull4/candidate timelines within bounded idle windows."""
import argparse,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
WORKER_SHA='f5d7e54569112fbf70870cb0c011c04db23039ded2d0d7ce80ebe07c4f279043'
MATRIX=[('main_before','main','d488218ad678a81497a6422849d03894a1886b1c',{}),('parent','parent','f53d8bb78fed6342c6140e6429ed0a716cc37f33',{}),('pull4','pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6',{}),('candidate','candidate','524098d74c98d18084fd71edb0d665190b5e0f45',{'DG_EARLY_SHARED_L2':'1','DG_L1_LOOKAHEAD':'2','DG_INTERLEAVE_NZ_MAX_TOKENS':'32','DG_META_SUBTIMER':'0'}),('main_after','main','d488218ad678a81497a6422849d03894a1886b1c',{})]

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def configure():
 old=load('bs1024_old_capture',Path(__file__).resolve().parents[1]/'bs1024_timeline/run.py');runner=old.configure()
 needle='if owned():cleanup()';assert runner.engine.SUPERVISOR.count(needle)==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace(needle,'for _cleanup_round in range(3):\n  if not owned():break\n  cleanup()')
 original=runner.jump_source
 def jump():
  code=original()
  needle="root='/dev/shm/bs1024-timeline-e5b6781b-node'+str(i);cfg=";assert code.count(needle)==1
  code=code.replace(needle,"root='/dev/shm/bs1024-trace2-e5b6781b-node'+str(i);cfg=")
  code=code.replace("'/tmp/bs1024-timeline-e5b6781b-run'","'/tmp/bs1024-trace2-e5b6781b-run'")
  assert code.count('stable=0;polls=0')==1 and code.count('if stable>=2:break')==1
  code=code.replace('stable=0;polls=0','stable=0;polls=0;idle_since=None')
  needle=" if snapshot.get('safe_to_use'):stable+=1\n else:stable=0";assert code.count(needle)==1
  code=code.replace(needle," if snapshot.get('safe_to_use'):\n  stable+=1\n  if idle_since is None:idle_since=time.monotonic()\n else:stable=0;idle_since=None")
  code=code.replace('if stable>=2:break','if stable>=3 and idle_since is not None and time.monotonic()-idle_since>=10:break')
  code=code.replace("'idle_wait_budget_seconds':3600","'stable_idle_seconds':10,'idle_wait_budget_seconds':3600")
  code=code.replace("'timeout':min(260,remaining)","'timeout':min(500,remaining)")
  compile(code,'bs1024-trace2-controller','exec');return code
 runner.jump_source=jump;return runner,old

def invoke(args,code,timeout,run=None):
 compile(code,'bs1024-remote','exec')
 command='python3 -' if run is None else shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+run,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
 with tempfile.TemporaryFile() as f:
  f.write(code.encode());f.seek(0);return json.loads(run_jump(args,command,input_file=f,timeout=timeout))

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 root=Path.cwd();prepared=json.loads((root/'bs1024-trace2-prepare.json').read_text())
 assert prepared['ready'] and not prepared['npu_started'] and len(prepared['nodes'])==8
 assert all(n['worker_sha256']==WORKER_SHA and n['references_verified'] and n['packages_verified']==['main','parent','pull4','candidate'] for n in prepared['nodes'])
 prior=json.loads((root/'early-shared-auto6-full.json').read_text());assert prior['state']=='BATCH_COMPLETE'
 assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in prior['completed_workers'] for n in w['nodes'])
 audit=root/'bs1024-trace2-audit';audit.mkdir(exist_ok=True);assert not(audit/'initial.json').exists(),'RUN_ALREADY_ATTEMPTED_INSPECT_STATE'
 (audit/'initial.json').write_text(json.dumps(prepared))
 runner,old=configure();base_jump=runner.jump_source
 guard=load('bs1024_hccl_guard',Path(__file__).resolve().parents[1]/'early_shared/auto3.py')
 results=[];workers=[];history=[];deadline=time.monotonic()+3600
 report={'state':'WAITING_IDLE','run_id':'bs1024-trace2-e5b6781b-20261215','results':results,'workers':workers,'retry_history':history}
 def save(state,run=None):
  report['state']=state
  if run:report['last_attempt_run_id']=run
  (root/'bs1024-trace2-full.json').write_text(json.dumps(report))
  out=old.compact(dict(report,workers=[]))
  out['completed_variants']=[r['variant'] for r in results];out['all_completed_owned_remaining_zero']=all(n.get('owned_remaining')==0 for w in workers for n in w['nodes'])
  out['attempt_count']=len(history);out['retry_history']=history[-10:]
  encoded=json.dumps(out,separators=(',',':'));assert len(encoded.encode())<16000,'SHORT_OUTPUT_LIMIT'
  (root/'bs1024-trace2-summary.json').write_text(encoded);return encoded
 save('WAITING_IDLE')
 for attempt in range(1,34):
  completed={r['variant'] for r in results};pending=[r for r in MATRIX if r[0] not in completed]
  if not pending:print(save('BATCH_COMPLETE'));return
  budget=int(deadline-time.monotonic())
  if budget<10:break
  variant,kind,revision,env=pending[0];label=variant+'_trace2_a'+str(attempt);run='bs1024-trace2-e5b6781b-20261215-a'+str(attempt)
  runner.MATRIX.clear();runner.MATRIX[1]=[(label,kind,revision,env)]
  def jump():
   code=base_jump();assert code.count('deadline=wait_started+3600')==1
   code=code.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
   code=code.replace('49600+BATCH*10+number',str(50500+attempt))
   compile(code,'bs1024-trace2-attempt','exec');return code
  runner.jump_source=jump
  code='BATCH=1\nRUN_ID='+repr(run)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
  (audit/'active.json').write_text(json.dumps({'run_id':run,'label':label,'variant':variant,'attempt':attempt}))
  current=invoke(args,code,min(4250,budget+640),run);assert current['run_id']==run
  (audit/(run+'.json')).write_text(json.dumps(current));report['last_attempt']=current
  history.append({'attempt':attempt,'variant':variant,'run_id':run,'state':current['state'],'idle_wait_seconds':current.get('idle_wait_seconds'),'npu_window_seconds':current.get('npu_window_seconds')})
  save(current['state'],run)
  if current['state']=='BATCH_COMPLETE':
   assert len(current['workers'])==1 and len(current['workers'][0]['nodes'])==8 and all(n.get('rc')==0 and n.get('owned_remaining')==0 for n in current['workers'][0]['nodes'])
   assert len(current['results'])==1;row=current['results'][0]
   assert row['revision']==revision and row['bs']==1024 and row['capacity']==1024 and row['correctness'] and row['bitwise_reference'] and row['timer_output_bitwise_equal'] and len(row['captures'])==3
   row.update(variant=variant,run_id=run);results.append(row);workers.extend(current['workers']);save('CONTINUING',run);continue
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':print(save(current['state'],run));return
  if current['state']=='FRESH_GATE_NOT_IDLE':continue
  label_found=guard.assert_clean_external(current);assert label_found==label
  external_nodes=[n['node'] for w in current['workers'] for n in w['nodes'] if 'external' in n.get('interference',[])]
  code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nEXTERNAL_NODES='+repr(external_nodes)+'\nCLASSIFIER='+repr(guard.CLASSIFIER)+'\n'+guard.LOG_CHECK
  diagnostic=invoke(args,code,45);(audit/(run+'-logs.json')).write_text(json.dumps(diagnostic))
  assert len(diagnostic['nodes'])==8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in diagnostic['nodes']),'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
  save('WAITING_IDLE_AFTER_EXTERNAL',run)
  if deadline-time.monotonic()>60:time.sleep(60)
 print(save('MONITOR_BUDGET_ENDED'));raise SystemExit(1)
if __name__=='__main__':main()
