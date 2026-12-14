"""Continue candidate measurements after verified external interference; one hour total budget."""
import argparse,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
OLD_RUN='early-shared-e5b6781b-20261214-1'
REV='524098d74c98d18084fd71edb0d665190b5e0f45'

def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def invoke(args,code,timeout,run=None):
 compile(code,'early-auto-remote','exec')
 command='python3 -' if run is None else shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+run,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
 with tempfile.TemporaryFile() as f:
  f.write(code.encode());f.seek(0);return json.loads(run_jump(args,command,input_file=f,timeout=timeout))

def assert_clean_external(report):
 assert report['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
 groups=report.get('workers',[]);assert len(groups)==1 and len(groups[0]['nodes'])==8,'UNEXPECTED_GROUPS'
 nodes=groups[0]['nodes'];assert all(n.get('owned_remaining')==0 for n in nodes),'CLEANUP_UNCONFIRMED'
 assert any('external' in n.get('interference',[]) for n in nodes),'NO_EXTERNAL_EVIDENCE'
 assert not any('unknown' in n.get('interference',[]) for n in nodes),'UNKNOWN_OCCUPANCY_STOP'
 return groups[0]['label']

def compact(report):
 rows=[]
 for r in report['results']:
  row={k:r[k] for k in ['variant','label','revision','bs','capacity','p50_us','p95_us','correctness','bitwise_reference','max_diff','batch_mean_max_rank_us','meta_samples','meta_cycles'] if k in r}
  if 'timer1' in r:
   t=r['timer1'];row['timer1']={k:t[k] for k in ['critical_rank','global_kernel_span_us','max_clock_error_bound_us','six_sections_us']}
   names=['AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_SHARED_GMM2_ISSUE','AIV_COMBINE_CQE_WAIT','AIV_FINAL_REDUCE_POLL','AIC_END_SYNC','AIV_OUTPUT_SYNC']
   row['timer1']['family_medians_us']={name:t['families_all_ranks'][name]['rank_median_max_lane_sum_us'] for name in names if name in t['families_all_ranks']}
  rows.append(row)
 return {'state':report['state'],'revision':REV,'results':rows,'attempts':report['attempts'],'completed_variants':report['completed_variants'],'last_run_id':report.get('last_run_id'),'all_completed_owned_remaining_zero':all(n.get('owned_remaining')==0 for w in report['completed_workers'] for n in w['nodes'])}

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 root=Path.cwd();previous=json.loads((root/'early-shared-auto-full.json').read_text());recovery=json.loads((root/'early-shared-recovery1.json').read_text())
 assert recovery['cleanup_confirmed'] and recovery['driver_status']=='EXITED' and recovery['run_id']==previous['last_run_id']
 assert recovery['jump_controllers_remaining']==0 and len(recovery['nodes'])==8
 assert all(n.get('owned_remaining')==0 and n.get('own_npu_pids')==0 and n.get('npu_queries_ok') for n in recovery['nodes'])
 assert len(recovery['worker_logs'])==8 and all(v['exists'] and not v.get('errors') for v in recovery['worker_logs'])
 identity=json.loads((root/'early-shared-pid-identity.json').read_text());assert len(identity['nodes'])==8
 assert all(n.get('cards') is not None and len(n['cards'])==8 and all(c['query_rc']==0 and all(p.get('classification')!='same_session_test' for p in c['processes']) for c in n['cards']) for n in identity['nodes']),'OLDER_OWNED_RUN_REMAINS'
 active=json.loads((root/'early-shared-auto1/active.json').read_text());label=active['label'];assert active['run_id']==recovery['run_id']
 module=load('early_auto_base',Path(__file__).with_name('run.py'));runner=module.configure()
 old=load('early_retry_log_guard',Path(__file__).resolve().parents[1]/'startup_opt/wait_retry.py')
 audit=root/'early-shared-auto2';audit.mkdir(exist_ok=True);guard=audit/'initial.json';assert not guard.exists(),'AUTO_ALREADY_STARTED_INSPECT_STATE'
 guard.write_text(json.dumps(previous))
 def logs(run,label):
  code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\n'+old.LOG_CHECK
  d=invoke(args,code,45);(audit/(run+'-'+label+'-logs.json')).write_text(json.dumps(d))
  assert len(d['nodes'])==8 and all(n.get('known') and not n.get('error_signals') for n in d['nodes']),'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
 logs(recovery['run_id'],label)
 deployment=json.loads((root/'early-shared-deploy-report.json').read_text());assert deployment['ready'] and len(deployment['nodes'])==8
 assert all(n['revision']==REV and n['binary_sha256']=='17a56952d49fab290a19a2e7069a3c1e16db06d9a0188d2646221adcf6e4d1f2' and n['worker_sha256']=='2e18ecd4e62592a448aa262753913c96bc77cc4d90d28fcb63d0afed3b898bca' for n in deployment['nodes'])
 matrix=list(runner.MATRIX[1])+list(runner.MATRIX[2])+list(runner.MATRIX[3])+list(runner.MATRIX[4]);assert [r[0] for r in matrix]==['early_default','lookahead1','lookahead0','nz64','meta_subtimer']
 assert runner.engine.SUPERVISOR.count('if owned():cleanup()')==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace('if owned():cleanup()', 'for _cleanup_round in range(3):\n  if not owned():break\n  cleanup()')
 base_jump=runner.jump_source;results=list(previous['results']);completed_workers=list(previous['completed_workers']);attempts=[];completed=set(previous['completed_variants']);deadline=time.monotonic()+3600
 assert not completed and not results and not completed_workers,'INSPECT_PARTIAL_RESULTS_BEFORE_RESUME'
 report={'state':'WAITING_IDLE','results':results,'completed_workers':completed_workers,'attempts':attempts,'completed_variants':[]}
 def save(state,last_run=None):
  report.update(state=state,completed_variants=[r[0] for r in matrix if r[0] in completed])
  if last_run:report['last_run_id']=last_run
  (root/'early-shared-auto2-full.json').write_text(json.dumps(report))
  encoded=json.dumps(compact(report),separators=(',',':'));assert len(encoded.encode())<16000,'SHORT_OUTPUT_LIMIT'
  (root/'early-shared-auto2-summary.json').write_text(encoded)
  return encoded
 save('WAITING_IDLE')
 for attempt in range(1,34):
  pending=[r for r in matrix if r[0] not in completed]
  if not pending:print(save('BATCH_COMPLETE'));return
  budget=int(deadline-time.monotonic())
  if budget<10:break
  variant,kind,sha,env=pending[0];label=variant+'_auto2_attempt'+str(attempt)
  run='early-shared-e5b6781b-20261214-resume2-a'+str(attempt)
  runner.MATRIX[1]=[(label,kind,sha,env)]
  def jump():
   code=base_jump();assert code.count('deadline=wait_started+3600')==1
   code=code.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
   needle='current_sizes=[64] if BATCH==3 else [32,64] if BATCH==4 else [32,64,128,256,512,1024]';assert code.count(needle)==1
   sizes=[64] if variant=='nz64' else [32,64] if variant=='meta_subtimer' else [32,64,128,256,512,1024]
   code=code.replace(needle,'current_sizes='+repr(sizes))
   code=code.replace('49700+BATCH*10+number',str(49900+attempt))
   return code
  runner.jump_source=jump
  code='BATCH=1\nRUN_ID='+repr(run)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
  (audit/'active.json').write_text(json.dumps({'run_id':run,'label':label,'variant':variant,'attempt':attempt}))
  current=invoke(args,code,min(4250,budget+640),run);assert current['run_id']==run
  (audit/(run+'.json')).write_text(json.dumps(current))
  attempts.append({'attempt':attempt,'variant':variant,'run_id':run,'state':current['state'],'idle_wait_seconds':current.get('idle_wait_seconds'),'npu_window_seconds':current.get('npu_window_seconds')})
  report['last_attempt']=current;save(current['state'],run)
  if current['state']=='BATCH_COMPLETE':
   assert len(current['workers'])==1 and all(n.get('rc')==0 and n.get('owned_remaining')==0 for n in current['workers'][0]['nodes'])
   expected=[64] if variant=='nz64' else [32,64] if variant=='meta_subtimer' else [32,64,128,256,512,1024]
   assert sorted(r['bs'] for r in current['results'])==expected
   for row in current['results']:assert row['correctness'] and row['bitwise_reference'];row['variant']=variant
   results.extend(current['results']);completed_workers.extend(current['workers']);completed.add(variant);save('CONTINUING',run)
   continue
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':print(save(current['state'],run));return
  if current['state']=='FRESH_GATE_NOT_IDLE':continue
  interrupted_label=assert_clean_external(current);assert interrupted_label==label
  logs(run,label)
  save('WAITING_IDLE_AFTER_EXTERNAL',run)
  if deadline-time.monotonic()>60:time.sleep(60)
 print(save('AUTO_BUDGET_ENDED'));raise SystemExit(1)
if __name__=='__main__':main()
