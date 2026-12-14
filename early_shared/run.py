"""Candidate-first EP64 experiments with separate PMU, timeline and META_SUB data."""
import argparse,importlib.util,json,shlex,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
RUN='early-shared-e5b6781b-20261214-1'
REV='524098d74c98d18084fd71edb0d665190b5e0f45'
TIMER_ANALYSIS = "\ndef analyze(ranks,bs):\n import statistics\n rows=[next(c for c in r['cases'] if c['bs']==bs) for r in ranks]\n assert len(rows)==64 and len({r['rank'] for r in rows})==64\n assert len({r['clock_reference'] for r in rows})==1\n assert all(r['correctness'] and r['timer_output_bitwise_equal'] for r in rows)\n critical=max(rows,key=lambda r:r['families']['KERNEL_TIMING']['last_us'])\n f=critical['families'];global_f={}\n for family in sorted({key for r in rows for key in r['families']}):\n  found=[r['families'][family] for r in rows if family in r['families']]\n  global_f[family]={'first_us':min(x['first_us'] for x in found),'last_us':max(x['last_us'] for x in found),\n    'max_lane_sum_us':max(x['max_lane_sum_us'] for x in found),'rank_median_max_lane_sum_us':statistics.median(x['max_lane_sum_us'] for x in found)}\n ready=global_f['AIV_COMBINE_WAIT']['last_us'];submit=global_f['AIV_COMBINE_URMA_SEND']['last_us'];reduced=global_f['AIV_REDUCE_ISSUE']['last_us']\n start=global_f['KERNEL_TIMING']['first_us'];end=global_f['KERNEL_TIMING']['last_us']\n compute_families=['AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_SHARED_GMM1_ISSUE','AIC_SHARED_GMM2_ISSUE','AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE']\n compute_start=min(global_f[x]['first_us'] for x in compute_families if x in global_f)\n compute_end=max(global_f[x]['last_us'] for x in compute_families if x in global_f)\n return {'bs':bs,'ranks':64,'captures_per_rank':1,'warmups_timer1':10,'revision':'cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','timer':1,'capacity':512,\n  'correctness':True,'timer_output_bitwise_equal':True,'critical_rank':critical['rank'],'global_kernel_span_us':end-start,\n  'rank_kernel_span_p50_us':statistics.median(r['families']['KERNEL_TIMING']['span_us'] for r in rows),\n  'max_clock_error_bound_us':max(r['clock_error_bound_us'] for r in rows),'max_release_skew_us':max(r['release_skew_us'] for r in rows),\n  'six_sections_us':{'metadata_global_envelope':global_f['AIV_METADATA']['last_us']-global_f['AIV_METADATA']['first_us'],\n   'max_single_AIC_metadata_plus_gmm1_wait':max(r['worst_aic_wait']['both_us'] for r in rows),\n   'compute_and_weight_issue_global_envelope':compute_end-compute_start,\n   'last_routed_FIX_observed_to_last_URMA_submit':submit-ready,\n   'last_URMA_submit_to_last_reduce_issue_end':reduced-submit,\n   'last_reduce_issue_end_to_kernel_end':end-reduced},\n  'boundaries_us_from_reference':{'kernel_start':start,'routed_FIX_last_observed':ready,'last_URMA_submit':submit,'last_reduce_issue_end':reduced,'kernel_end':end},\n  'families_all_ranks':global_f,'critical_rank_families':f,'critical_rank_wait':critical['worst_aic_wait'],\n  'interpretation':'Overlapping scalar issue/wait envelopes; not additive hardware stage times. FIX observed and reduce issue end are proxies, not exact publication timestamps.'}\n"
ANALYSIS=r'''
def summarize_group(ranks,label,revision,sizes):
 assert sorted(r['rank'] for r in ranks)==list(range(64))
 assert all(r['revision']==revision and r['label']==label for r in ranks)
 results=[]
 for j,bs in enumerate(sizes):
  cases=[r['cases'][j] for r in ranks]
  assert all(c['bs']==bs and c['correctness'] and c['bitwise_reference'] for c in cases)
  if label.startswith('meta_subtimer'):
   assert all(c['meta_calls']==2 for c in cases)
   values=[v for r in ranks for v in r['meta_subtimer'] if v['bs']==bs]
   assert len(values)==128
   assert all(sum(v['rank']==rank for v in values)==2 for rank in range(64))
   names=['stage','send_cnt','send_meta','recv_cnt','barrier','total']
   cycles={name:{'min':min(v[name] for v in values),'median':statistics.median(v[name] for v in values),'max':max(v[name] for v in values)} for name in names}
   results.append({'label':label,'revision':revision,'bs':bs,'ranks':64,'correctness':True,'bitwise_reference':True,'meta_samples':128,'meta_cycles':cycles})
   continue
  assert all(len(c['samples_us'])==30 and c['references']==cases[0]['references'] and c['continuous_checks']==32 and c['batch_calls']==20 for c in cases)
  maxima=[max(c['samples_us'][k] for c in cases) for k in range(30)]
  assert all(math.isfinite(v) and v>0 for v in maxima)
  ordered=sorted(maxima);q=.95*(len(ordered)-1)
  row={'label':label,'revision':revision,'bs':bs,'capacity':1024 if bs>512 else 512,'ranks':64,'samples':30,'p50_us':statistics.median(maxima),'p95_us':ordered[int(q)]+(q-int(q))*(ordered[math.ceil(q)]-ordered[int(q)]),'correctness':True,'max_diff':max(c['max_diff'] for c in cases),'bitwise_reference':True,'continuous_checks_per_rank':32,'batch_calls':20,'batch_mean_max_rank_us':max(c['batch_mean_us'] for c in cases)}
  if label.startswith('early_default') and bs in [32,64,128]:
   traces=[dict(r,cases=[r['cases'][j]['timer_capture']]) for r in ranks]
   timeline=analyze(traces,bs);timeline['revision']=revision
   row['timer1']=timeline
  results.append(row)
 return results
'''
META_COLLECT=r'''
if LABEL.startswith('meta_subtimer'):
 import re
 fields=['rank','bs','stage','send_cnt','send_meta','recv_cnt','barrier','total']
 pattern=r'META_SUB rank=(\d+) bs=(\d+) stage=(\d+) send_cnt=(\d+) send_meta=(\d+) recv_cnt=(\d+) barrier=(\d+) total=(\d+)'
 events=[dict(zip(fields,map(int,m))) for m in re.findall(pattern,(base/'worker.log').read_text(errors='replace'))]
 assert len(events)==32,'META_SUB_MISSING_OR_DUPLICATE'
 for event in events:
  assert INDEX*8<=event['rank']<INDEX*8+8 and event['bs'] in [32,64]
  assert sum(event[n] for n in ['stage','send_cnt','send_meta','recv_cnt','barrier'])==event['total'],'META_SUB_SUM_MISMATCH'
 for row in rows:row['meta_subtimer']=[v for v in events if v['rank']==row['rank']]
'''
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def configure():
 base=load('early_performance_base',Path(__file__).resolve().parents[1]/'startup_opt/run.py');runner=base.configure()
 def env(look=2,nz=32,meta=0):return {'DG_EARLY_SHARED_L2':'1','DG_L1_LOOKAHEAD':str(look),'DG_INTERLEAVE_NZ_MAX_TOKENS':str(nz),'DG_META_SUBTIMER':str(meta)}
 runner.MATRIX.clear();runner.MATRIX.update({1:[('early_default','candidate',REV,env())],2:[('lookahead1','candidate',REV,env(look=1)),('lookahead0','candidate',REV,env(look=0))],3:[('nz64','candidate',REV,env(nz=64))],4:[('meta_subtimer','candidate',REV,env(meta=2))]})
 needle="str(root/'worker_startup.py')";assert runner.engine.SUPERVISOR.count(needle)==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace(needle,"str(root/'worker_early_shared.py')")
 needle="print(json.dumps(rows,separators=(',',':')))";assert runner.engine.COLLECT.count(needle)==1
 runner.engine.COLLECT=runner.engine.COLLECT.replace(needle,META_COLLECT+'\n'+needle)
 original=runner.jump_source
 def jump():
  code=original()
  needle="root=('/dev/shm/' if i==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(i);cfg=";assert code.count(needle)==1
  code=code.replace(needle,"root='/dev/shm/early-shared-e5b6781b-node'+str(i);cfg=")
  code=code.replace("'/tmp/small-bs-opt-e5b6781b-run'","'/tmp/early-shared-e5b6781b-run'")
  code=code.replace('current_sizes=[1024] if BATCH==5 else [32,64,128,256,512,1024]',"current_sizes=[64] if BATCH==3 else [32,64] if BATCH==4 else [32,64,128,256,512,1024]")
  code=code.replace('49300+BATCH*10+number','49700+BATCH*10+number')
  code=code.replace("'timeout':min(260,remaining)","'timeout':min(500,remaining)")
  start=code.index('   for j,bs in enumerate(current_sizes):');end=code.index("   report['state']='BATCH_COMPLETE'",start)
  code=code[:start]+"   report['results'].extend(summarize_group(all_ranks,label,sha,current_sizes))\n"+code[end:]
  needle="report={'batch':BATCH";assert code.count(needle)==1
  code=code.replace(needle,TIMER_ANALYSIS+'\n'+ANALYSIS+'\n'+needle)
  compile(code,'early-shared-jump','exec');return code
 runner.jump_source=jump;return runner

def compact(report):
 out={k:v for k,v in report.items() if k not in ['results','workers']};out['results']=[]
 for row in report.get('results',[]):
  row=dict(row)
  if 'timer1' in row:
   timer=row['timer1'];row['timer1']={k:v for k,v in timer.items() if k not in ['families_all_ranks','critical_rank_families']}
   row['timer1']['family_medians_us']={k:v['rank_median_max_lane_sum_us'] for k,v in timer['families_all_ranks'].items()}
  out['results'].append(row)
 out['workers']=[{'label':w['label'],'nodes':[{k:n[k] for k in ['node','rc','owned_remaining','error_type','interference'] if k in n} for n in w['nodes']]} for w in report.get('workers',[])]
 return out

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 assert args['run_id']==RUN and args['batch'] in [1,2,3,4]
 root=Path.cwd();prepared=json.loads((root/'early-shared-deploy-report.json').read_text());assert prepared['ready'] and len(prepared['nodes'])==8
 assert all(n['revision']==REV and n['references_verified'] and n['import_ok'] for n in prepared['nodes'])
 batch=args['batch'];audit=root/f'early-shared-batch{batch}-attempt1.json';assert not audit.exists(),'ATTEMPT_ALREADY_EXISTS_INSPECT_STATE'
 audit.write_text(json.dumps({'run_id':RUN,'batch':batch,'revision':REV,'state':'DISPATCHING'}))
 runner=configure();code='BATCH='+str(batch)+'\nRUN_ID='+repr(RUN)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
 command=shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+RUN,'MEGAMOE_CONTROLLER_BATCH='+str(batch),'python3','-'])
 with tempfile.TemporaryFile() as f:
  f.write(code.encode());f.seek(0);result=json.loads(run_jump(args,command,input_file=f,timeout=4250))
 (root/f'early-shared-batch{batch}-full.json').write_text(json.dumps(result));audit.write_text(json.dumps({'run_id':RUN,'batch':batch,'state':result['state']}))
 encoded=json.dumps(compact(result),separators=(',',':'));assert len(encoded.encode())<16000
 (root/f'early-shared-batch{batch}-summary.json').write_text(encoded);print(encoded)
 if result['state']!='BATCH_COMPLETE':raise SystemExit(1)
if __name__=='__main__':main()
