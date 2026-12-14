"""Resume only pending timer groups during a one-hour occupancy window."""
import argparse,hashlib,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
VARIANTS=['pull4_timer1','startup_timer1','defer64_timer1']
SIZES=[32,64,128]
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 root=Path.cwd();source=Path(__file__).resolve().parent
 capture=load('timer_capture_resume',source/'timer_capture.py')
 logcheck=load('strict_retry_logcheck',source/'wait_retry.py').LOG_CHECK
 assert args['run_id']==capture.RUN and args['batch']==1
 path=root/'startup-opt-timer1-full.json';saved=json.loads(path.read_text())
 assert saved['run_id']==capture.RUN and saved['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
 assert all(n.get('owned_remaining')==0 for w in saved['workers'] for n in w['nodes'])
 audit=root/'startup-opt-timer1-auto';audit.mkdir(exist_ok=True)
 assert not(audit/'initial.json').exists(),'AUTO_TIMER_ALREADY_ATTEMPTED_INSPECT_STATE'
 (audit/'initial.json').write_text(json.dumps(saved))
 def inspect(label):
  with tempfile.TemporaryFile() as f:
   f.write(('RUN='+repr(capture.RUN)+'\nLABEL='+repr(label)+'\n'+logcheck).encode());f.seek(0)
   result=json.loads(run_jump(args,'python3 -',input_file=f,timeout=45))
  (audit/(label+'-logcheck.json')).write_text(json.dumps(result))
  return len(result['nodes'])==8 and all(n.get('known') and not n['error_signals'] for n in result['nodes'])
 def interrupted(report):
  assert all(n.get('owned_remaining')==0 for w in report['workers'] for n in w['nodes']),'CLEANUP_UNKNOWN_STOP'
  failed=[w for w in report['workers'] if any(n.get('rc')!=0 or n.get('interference') for n in w['nodes'])]
  assert len(failed)==1 and any('external' in n.get('interference',[]) for n in failed[0]['nodes']),'NON_OCCUPANCY_FAILURE_STOP'
  assert inspect(failed[0]['label']),'TIMER_WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
 interrupted(saved)
 with tempfile.TemporaryFile() as f:
  f.write(('WORKER='+repr(capture.WORKER)+'\n'+capture.DEPLOY).encode());f.seek(0)
  deployment=json.loads(run_jump(args,'python3 -',input_file=f,timeout=55))
 want=hashlib.sha256(capture.WORKER.encode()).hexdigest()
 assert len(deployment['nodes'])==8 and all(n.get('worker_sha256')==want and n.get('packages_verified') and n.get('references_verified') for n in deployment['nodes']),'TIMER_PRECHECK_FAILED'
 (audit/'deployment.json').write_text(json.dumps(deployment))
 runner=capture.configure();matrix=list(runner.MATRIX[1]);base_jump=runner.jump_source
 results=[];workers=[];history=[];deadline=time.monotonic()+3600
 # Previous failed baseline produced no validated capture. Stop if evidence differs.
 assert saved['results']==[],'UNEXPECTED_PRIOR_RESULTS_INSPECT_BEFORE_RESUME'
 def save(report):
  current=dict(report)
  current['results']=list(results);current['workers']=list(workers)+current.get('workers',[])
  current['capture_retry_history']=list(history)
  path.write_text(json.dumps(current));summary=capture.compact(current)
  encoded=json.dumps(summary,separators=(',',':'))
  if len(encoded.encode())>60000:
   for row in summary['results']:row.pop('critical_rank_families',None)
   encoded=json.dumps(summary,separators=(',',':'))
  assert len(encoded.encode())<60000,'COMPACT_TIMER_OUTPUT_TOO_LARGE'
  (root/'startup-opt-timer1-summary.json').write_text(encoded)
  return encoded
 for attempt in range(1,34):
  complete={r['variant'] for r in results}
  pending=[row for row in matrix if row[0] not in complete]
  if not pending:break
  budget=int(deadline-time.monotonic())
  if budget<10:break
  current_matrix=[(name+'_attempt'+str(attempt),kind,revision,env) for name,kind,revision,env in pending]
  variant_map={row[0]:pending[i][0] for i,row in enumerate(current_matrix)}
  runner.MATRIX[1]=current_matrix
  def jump():
   code=base_jump();assert code.count('deadline=wait_started+3600')==1
   return code.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
  runner.jump_source=jump
  code='BATCH=1\nRUN_ID='+repr(capture.RUN)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
  command=shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+capture.RUN,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
  with tempfile.TemporaryFile() as f:
   f.write(code.encode());f.seek(0)
   current=json.loads(run_jump(args,command,input_file=f,timeout=min(4500,budget+720)))
  assert current['run_id']==capture.RUN
  (audit/('attempt'+str(attempt)+'.json')).write_text(json.dumps(current))
  assert all(n.get('owned_remaining')==0 for w in current.get('workers',[]) for n in w['nodes']),'CLEANUP_UNKNOWN_STOP'
  for label in {r['label'] for r in current['results']}:
   rows=[r for r in current['results'] if r['label']==label]
   assert sorted(r['bs'] for r in rows)==SIZES
   assert all(r['correctness'] and r['timer_output_bitwise_equal'] for r in rows)
   states=[w for w in current['workers'] if w['label']==label]
   assert len(states)==1 and len(states[0]['nodes'])==8 and all(n.get('rc')==0 for n in states[0]['nodes'])
   for r in rows:r['variant']=variant_map[label];r['capture_attempt']=attempt
   results.extend(rows);workers.extend(states)
  assert len({(r['variant'],r['bs']) for r in results})==len(results),'DUPLICATE_CAPTURE_STOP'
  current_workers=current.get('workers',[])
  current['workers']=[w for w in current_workers if not any(w['label']==done['label'] for done in workers)]
  history.append({'attempt':attempt,'state':current['state'],'idle_wait_seconds':current.get('idle_wait_seconds'),'npu_window_seconds':current.get('npu_window_seconds'),'completed_variants':sorted({r['variant'] for r in results})})
  save(current)
  if len(results)==9:
   current['state']='BATCH_COMPLETE';print(save(current));return
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':print(save(current));return
  if current['state']=='FRESH_GATE_NOT_IDLE':save(current);continue
  # Inspect the unmerged attempt's failed group and check every node before retrying.
  interrupted({**current,'workers':current_workers})
  save(current)
  if deadline-time.monotonic()>60:time.sleep(60)
 current={'run_id':capture.RUN,'batch':1,'state':'TIMER_RETRY_BUDGET_ENDED','started_npu':bool(history),'workers':[]}
 print(save(current))
if __name__=='__main__':main()
