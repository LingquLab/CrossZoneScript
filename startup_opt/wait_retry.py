"""Bound default-only retries to one hour; never retry a kernel error or unknown cleanup."""
import argparse,contextlib,importlib.util,io,json,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
RUN='startup-opt-e5b6781b-20261214-1'
LOG_CHECK=r'''
import concurrent.futures,json,shlex,subprocess
CPU="""
import json,pathlib,re
root=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
p=root/'worker.log'
if not p.is_file():
 print(json.dumps({'node':NODE,'known':False}));raise SystemExit(0)
with p.open('rb') as f:
 f.seek(max(0,p.stat().st_size-64000));text=f.read().decode('utf-8',errors='replace')
patterns=['Traceback (most recent call last)', 'AssertionError:', 'RuntimeError:', ': error:', 'Segmentation fault', 'CONTINUOUS_OUTPUT_MISMATCH', 'REFERENCE_NOT_BITWISE_EQUAL', 'DRAIN_CALL_OUTPUT_MISMATCH']
print(json.dumps({'node':NODE,'known':True,'error_signals':[x for x in patterns if x in text],'log_bytes':p.stat().st_size,'rank_records':len(list(root.glob('rank*.json')))}))
"""
def check(i):
 code='RUN='+repr(RUN)+'\nLABEL='+repr(LABEL)+'\nNODE='+str(i)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],input=code,text=True,capture_output=True,timeout=25)
 try:return json.loads(p.stdout) if p.returncode==0 else {'node':i,'known':False}
 except ValueError:return {'node':i,'known':False}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(check,range(8)))
print(json.dumps({'nodes':rows}))
'''
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']==RUN and args['batch']==1
 root=Path.cwd();path=root/'small-bs-opt-run-batch1.json';previous=json.loads(path.read_text())
 assert previous['run_id']==RUN and previous['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
 assert all(n.get('owned_remaining')==0 for w in previous['workers'] for n in w['nodes'])
 baseline=[r for r in previous['results'] if r['label']=='pull4_baseline']
 assert sorted(r['bs'] for r in baseline)==[32,64,128,256,512,1024]
 assert all(r['correctness'] and r['bitwise_reference'] for r in baseline)
 base_workers=[w for w in previous['workers'] if w['label']=='pull4_baseline']
 assert len(base_workers)==1 and all(n['rc']==0 for n in base_workers[0]['nodes'])
 assert json.loads((root/'startup-opt-deploy-report.json').read_text())['ready']
 audit=root/'startup-opt-default-auto';audit.mkdir(exist_ok=True)
 guard=audit/'initial.json';assert not guard.exists(),'AUTO_SEQUENCE_ALREADY_ATTEMPTED_INSPECT_STATE'
 guard.write_text(json.dumps(previous))
 end=time.monotonic()+3600;history=[]
 for number in range(2,34):
  budget=int(end-time.monotonic())
  if budget<10:break
  label='startup_default_retry'+str(number)
  spec=importlib.util.spec_from_file_location('startup_auto_config_'+str(number),Path(__file__).with_name('run.py'))
  module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);runner=module.configure()
  runner.MATRIX[1]=[(label,'startup',module.CAND,{})]
  original=runner.jump_source
  def jump():
   source=original()
   assert source.count('deadline=wait_started+3600')==1
   return source.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
  runner.jump_source=jump
  output=io.StringIO();status=0
  try:
   with contextlib.redirect_stdout(output):runner.main()
  except SystemExit as e:status=e.code if isinstance(e.code,int) else 1
  finally:(audit/(label+'-controller.log')).write_text(output.getvalue())
  current=json.loads(path.read_text());assert current['run_id']==RUN
  assert all(r['label']==label for r in current['results']),'UNEXPECTED_SAVED_REPORT_STOP'
  (audit/(label+'.json')).write_text(json.dumps(current))
  current['results']=baseline+current['results'];current['workers']=base_workers+current.get('workers',[])
  current['default_retry_history']=history
  path.write_text(json.dumps(current))
  if current['state']=='BATCH_COMPLETE':
   rows=[r for r in current['results'] if r['label']==label]
   assert sorted(r['bs'] for r in rows)==[32,64,128,256,512,1024]
   assert all(r['correctness'] and r['bitwise_reference'] and r['continuous_checks_per_rank']==32 for r in rows)
   assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in current['workers'] for n in w['nodes'])
   current['default_completed_label']=label;path.write_text(json.dumps(current))
   print(json.dumps(current,separators=(',',':')));return
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':
   print(json.dumps(current,separators=(',',':')));return
  if current['state']=='FRESH_GATE_NOT_IDLE':
   history.append({'label':label,'reason':'FRESH_GATE_NOT_IDLE'});continue
  groups=[w for w in current['workers'] if w['label']==label]
  safe=len(groups)==1 and len(groups[0]['nodes'])==8 and all(n.get('owned_remaining')==0 for n in groups[0]['nodes']) and any('external' in n.get('interference',[]) for n in groups[0]['nodes'])
  if not safe:
   print(json.dumps(current,separators=(',',':')));raise SystemExit(status or 1)
  with tempfile.TemporaryFile() as f:
   f.write(('RUN='+repr(RUN)+'\nLABEL='+repr(label)+'\n'+LOG_CHECK).encode());f.seek(0)
   diagnostic=json.loads(run_jump(args,'python3 -',input_file=f,timeout=45))
  (audit/(label+'-logs.json')).write_text(json.dumps(diagnostic))
  if len(diagnostic['nodes'])!=8 or not all(n.get('known') and not n['error_signals'] for n in diagnostic['nodes']):
   current['retry_stopped_diagnostic']=diagnostic;path.write_text(json.dumps(current));print(json.dumps(current,separators=(',',':')));raise SystemExit(1)
  history.append({'label':label,'reason':'EXTERNAL_OCCUPANCY','npu_window_seconds':current.get('npu_window_seconds'),'all_owned_remaining_zero':True,'error_signals':False})
  current['default_retry_history']=history;path.write_text(json.dumps(current))
  # Yield after interrupted work before the next idle gate. Keep every wait at most 60s.
  if end-time.monotonic()>60:time.sleep(60)
 current=json.loads(path.read_text());current['state']='DEFAULT_RETRY_BUDGET_ENDED';current['default_retry_history']=history
 path.write_text(json.dumps(current));print(json.dumps(current,separators=(',',':')))
if __name__=='__main__':main()
