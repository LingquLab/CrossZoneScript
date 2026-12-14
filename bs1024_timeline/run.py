"""Bracket BS1024 fixed revisions with timer=0 PMU and three timer=1 captures per rank."""
import argparse,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
RUN='bs1024-timeline-e5b6781b-20261214-1'
VARIANTS=['main_before','parent','pull4','startup','main_after']
SECTIONS=['metadata_global_envelope','max_single_AIC_metadata_plus_gmm1_wait','compute_and_weight_issue_global_envelope','last_routed_FIX_observed_to_last_URMA_submit','last_URMA_submit_to_last_reduce_issue_end','last_reduce_issue_end_to_kernel_end']
FAMILIES=['AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM2_WAIT','AIV_DISPATCH_BLOCK','AIV_DISPATCH_WAIT','AIV_DISPATCH_SYNC','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE','AIV_COMBINE_WAIT','AIV_COMBINE_URMA_SEND','AIV_COMBINE_CQE_WAIT','AIV_COMBINE_MTE_PREFIX','AIV_COMBINE_MTE_DRAIN','AIV_FINAL_REDUCE_POLL','AIV_REDUCE_ISSUE','AIC_END_SYNC','AIV_OUTPUT_SYNC']
BOUNDARIES=['kernel_end','routed_FIX_observed','URMA_submit_end','shared_FIX_observed','reduce_issue_end','CQE_wait_end']
ANALYSIS=r'''
def analyze1024(ranks):
 import math,statistics
 assert sorted(r['rank'] for r in ranks)==list(range(64))
 cases=[r['cases'][0] for r in ranks]
 assert all(len(r['cases'])==1 for r in ranks)
 assert all(c['bs']==1024 and c['capacity']==1024 and c['correctness'] and c['bitwise_reference'] and c['timer_output_bitwise_equal'] and len(c['samples_us'])==30 and len(c['captures'])==3 and c['references']==cases[0]['references'] for c in cases)
 maxima=[max(c['samples_us'][i] for c in cases) for i in range(30)]
 assert all(math.isfinite(value) and value>0 for value in maxima)
 ordered=sorted(maxima);q=.95*(len(ordered)-1)
 captures=[]
 for replicate in range(3):
  selected=[]
  for rank in ranks:
   case=rank['cases'][0]['captures'][replicate]
   assert case['capture']==replicate and case['capacity']==1024 and case['bs']==1024
   selected.append(dict(rank,cases=[case]))
  row=analyze(selected,1024);row['capacity']=1024;row['capture']=replicate
  captures.append(row)
 return {'label':ranks[0]['label'],'revision':ranks[0]['revision'],'bs':1024,'capacity':1024,'ranks':64,'samples':30,'correctness':True,'bitwise_reference':True,'timer_output_bitwise_equal':True,'timer0_p50_us':statistics.median(maxima),'timer0_p95_us':ordered[int(q)]+(q-int(q))*(ordered[math.ceil(q)]-ordered[int(q)]),'captures':captures}
'''
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def configure():
 capture=load('bs1024_capture_base',Path(__file__).resolve().parents[1]/'startup_opt/timer_capture.py')
 runner=capture.configure()
 runner.MATRIX[1]=[('main_before','main','d488218ad678a81497a6422849d03894a1886b1c',{}),('parent','parent','f53d8bb78fed6342c6140e6429ed0a716cc37f33',{}),('pull4','pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6',{}),('startup','startup','0fd0efd747076001daa28d2f18e06c4a1af2224c',{}),('main_after','main','d488218ad678a81497a6422849d03894a1886b1c',{})]
 needle="str(root/'worker_startup_timer1.py')";assert runner.engine.SUPERVISOR.count(needle)==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace(needle,"str(root/'worker_bs1024_timeline.py')")
 original=runner.jump_source
 def jump():
  code=original()
  needle="root=('/dev/shm/' if i==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(i);cfg="
  assert code.count(needle)==1
  code=code.replace(needle,"root='/dev/shm/bs1024-timeline-e5b6781b-node'+str(i);cfg=")
  code=code.replace("'/tmp/small-bs-opt-e5b6781b-run'","'/tmp/bs1024-timeline-e5b6781b-run'")
  assert code.count("'sizes':[32,64,128]")==1
  code=code.replace("'sizes':[32,64,128]","'sizes':[1024]")
  needle="   for bs in [32,64,128]:report['results'].append(analyze(all_ranks,bs))"
  assert code.count(needle)==1
  code=code.replace(needle,"   report['results'].append(analyze1024(all_ranks))")
  code=code.replace('49500+BATCH*10+number','49600+BATCH*10+number')
  assert code.count("report={'batch':BATCH")==1
  code=code.replace("report={'batch':BATCH",ANALYSIS+"\nreport={'batch':BATCH",1)
  compile(code,'bs1024-controller','exec');return code
 runner.jump_source=jump;compile(jump(),'bs1024-controller','exec');return runner

def compact(report):
 import statistics
 def rounded(value):return round(value,4) if isinstance(value,(int,float)) else value
 out={k:report[k] for k in ['run_id','state','batch','started_npu','idle_wait_budget_seconds','idle_polls','idle_wait_seconds','npu_window_seconds','retry_history'] if k in report}
 out.update(bs=1024,capacity=1024,ranks=64,captures_per_rank=3,section_columns=SECTIONS,family_columns=FAMILIES,critical_boundary_columns=BOUNDARIES)
 out['results']=[]
 for row in report.get('results',[]):
  captures=row['captures']
  family_values=[]
  for family in FAMILIES:
   values=[r['families_all_ranks'].get(family,{}).get('rank_median_max_lane_sum_us') for r in captures]
   family_values.append(rounded(statistics.median(values)) if all(v is not None for v in values) else None)
  out['results'].append({'variant':row.get('variant',row['label']),'label':row['label'],'revision':row['revision'],'correctness':row['correctness'],'bitwise_reference':row['bitwise_reference'],'timer_output_bitwise_equal':row['timer_output_bitwise_equal'],'p50_us':rounded(row['timer0_p50_us']),'p95_us':rounded(row['timer0_p95_us']),'timer1_spans_us':[rounded(r['global_kernel_span_us']) for r in captures],'clock_error_bound_us':rounded(max(r['max_clock_error_bound_us'] for r in captures)),'section_medians_us':[rounded(statistics.median(r['six_sections_us'][name] for r in captures)) for name in SECTIONS],'family_medians_us':family_values,'critical_ranks':[r['critical_rank'] for r in captures],'critical_boundaries_us':[[rounded(r['critical_rank_boundaries_us'][name]) for name in BOUNDARIES] for r in captures],'reduce_counts_median':[r['reduce_issue_counts']['median'] for r in captures]})
 out['workers']=[{'label':w['label'],'nodes':[{k:n[k] for k in ['node','rc','owned_remaining','error_type'] if k in n} for n in w['nodes']]} for w in report.get('workers',[])]
 return out

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']==RUN and args['batch']==1
 root=Path.cwd();prepared=json.loads((root/'bs1024-timeline-prepare.json').read_text())
 assert prepared['ready'] and not prepared['npu_started'] and len(prepared['nodes'])==8
 assert all(n['worker_sha256']=='1e9d12eab8c3291149bca211f593b587c724e5abddb5997cd7d909900e9157cc' and n['references_verified'] and n['packages_verified']==['main','parent','pull4','startup'] for n in prepared['nodes'])
 previous=json.loads((root/'startup-opt-timer1-full.json').read_text())
 assert previous['state']=='BATCH_COMPLETE' and all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in previous['workers'] for n in w['nodes'])
 audit=root/'bs1024-timeline-audit';audit.mkdir(exist_ok=True)
 assert not(audit/'initial.json').exists(),'RUN_ALREADY_ATTEMPTED_INSPECT_STATE'
 (audit/'initial.json').write_text(json.dumps(prepared))
 runner=configure();matrix=list(runner.MATRIX[1]);base_jump=runner.jump_source
 logcheck=load('bs1024_logcheck',Path(__file__).resolve().parents[1]/'startup_opt/wait_retry.py').LOG_CHECK
 results=[];workers=[];history=[];deadline=time.monotonic()+3600
 def save(report):
  current=dict(report,results=list(results),workers=list(workers)+report.get('workers',[]),retry_history=list(history))
  (root/'bs1024-timeline-full.json').write_text(json.dumps(current))
  encoded=json.dumps(compact(current),separators=(',',':'));assert len(encoded.encode())<16000,'SHORT_OUTPUT_LIMIT'
  (root/'bs1024-timeline-summary.json').write_text(encoded)
  return encoded
 for attempt in range(1,34):
  complete={r['variant'] for r in results};pending=[r for r in matrix if r[0] not in complete]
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
  code='BATCH=1\nRUN_ID='+repr(RUN)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
  command=shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+RUN,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
  with tempfile.TemporaryFile() as f:
   f.write(code.encode());f.seek(0)
   current=json.loads(run_jump(args,command,input_file=f,timeout=min(4500,budget+720)))
  assert current['run_id']==RUN
  (audit/('attempt'+str(attempt)+'.json')).write_text(json.dumps(current))
  assert all(n.get('owned_remaining')==0 for w in current.get('workers',[]) for n in w['nodes']),'CLEANUP_UNKNOWN_STOP'
  for row in current['results']:
   assert row['label'] in variant_map and row['bs']==1024 and len(row['captures'])==3 and row['correctness'] and row['bitwise_reference']
   states=[w for w in current['workers'] if w['label']==row['label']]
   assert len(states)==1 and len(states[0]['nodes'])==8 and all(n.get('rc')==0 for n in states[0]['nodes'])
   row['variant']=variant_map[row['label']];row['capture_attempt']=attempt;results.append(row);workers.extend(states)
  assert len({r['variant'] for r in results})==len(results),'DUPLICATE_GROUP_STOP'
  current_workers=current.get('workers',[])
  current['workers']=[w for w in current_workers if not any(w['label']==done['label'] for done in workers)]
  history.append({'attempt':attempt,'state':current['state'],'idle_wait_seconds':current.get('idle_wait_seconds'),'npu_window_seconds':current.get('npu_window_seconds'),'completed_variants':sorted({r['variant'] for r in results})})
  save(current)
  if len(results)==5:
   current['state']='BATCH_COMPLETE';print(save(current));return
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':print(save(current));return
  if current['state']=='FRESH_GATE_NOT_IDLE':continue
  if current['state']=='WINDOW_BUDGET_ENDED':
   assert all(n.get('rc')==0 for w in current_workers for n in w['nodes'])
  else:
   failed=[w for w in current_workers if any(n.get('rc')!=0 or n.get('interference') for n in w['nodes'])]
   assert len(failed)==1 and any('external' in n.get('interference',[]) for n in failed[0]['nodes']),'NON_OCCUPANCY_FAILURE_STOP'
   label=failed[0]['label']
   with tempfile.TemporaryFile() as f:
    f.write(('RUN='+repr(RUN)+'\nLABEL='+repr(label)+'\n'+logcheck).encode());f.seek(0)
    diagnostic=json.loads(run_jump(args,'python3 -',input_file=f,timeout=45))
   (audit/(label+'-logs.json')).write_text(json.dumps(diagnostic))
   assert len(diagnostic['nodes'])==8 and all(n.get('known') and not n['error_signals'] for n in diagnostic['nodes']),'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
  if deadline-time.monotonic()>60:time.sleep(60)
 print(save({'run_id':RUN,'batch':1,'state':'RETRY_BUDGET_ENDED','started_npu':bool(history),'workers':[]}))
if __name__=='__main__':main()
