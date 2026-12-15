"""Independent 13ccc51 BS1024 orthogonal ablations and small-BS structure diagnostics."""
import argparse,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
REV='13ccc51c8fb31af7ab0adc795d4da1cee82969bd'
MAIN='d488218ad678a81497a6422849d03894a1886b1c'
PULL4='cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6'

def experiment(**kwargs):
 result={'DG_DISPATCH_STAGGER':'1','DG_PUSH_EARLY_SUBMIT':'1','DG_PUSH_MODE':'0','DG_L1_LOOKAHEAD':'2','DG_INTERLEAVE_NZ_MAX_TOKENS':'32','DG_META_SUBTIMER':'0'}
 result.update({k:str(v) for k,v in kwargs.items()});return result

def matrix(phase,args):
 if phase==1:
  return [('main_before','main',MAIN,{},[1024]),('cb_reference','pull4',PULL4,{},[1024]),('Base','candidate',REV,experiment(),[1024]),('A1','candidate',REV,experiment(DG_DISPATCH_STAGGER=0),[1024]),('A2','candidate',REV,experiment(DG_PUSH_EARLY_SUBMIT=0),[1024]),('A3','candidate',REV,experiment(DG_PUSH_MODE=1),[1024]),('A4','candidate',REV,experiment(DG_PUSH_MODE=2),[1024]),('Base_after','candidate',REV,experiment(),[1024]),('main_after','main',MAIN,{},[1024])]
 if phase==2:
  return [('Base_small','candidate',REV,experiment(),[32,64]),('B_lookahead1','candidate',REV,experiment(DG_L1_LOOKAHEAD=1),[32,64]),('B_lookahead0','candidate',REV,experiment(DG_L1_LOOKAHEAD=0),[32,64]),('B_nz64','candidate',REV,experiment(DG_INTERLEAVE_NZ_MAX_TOKENS=64),[64]),('meta_subtimer13','candidate',REV,experiment(DG_META_SUBTIMER=2),[32,64])]
 assert phase==3
 variants=args['variants'];assert isinstance(variants,list) and 1<=len(variants)<=4
 rows=[('Base_scan','candidate',REV,experiment(),[32,64,128,256,512,1024])]
 for entry in variants:
  import re
  assert re.fullmatch(r'A5_[a-zA-Z0-9_]{1,32}',entry['name'])
  env=entry['env'];assert env and set(env)<={'DG_DISPATCH_STAGGER','DG_PUSH_EARLY_SUBMIT','DG_PUSH_MODE'}
  assert all(str(v) in ['0','1','2'] for v in env.values())
  rows.append((entry['name'],'candidate',REV,experiment(**env),[32,64,128,256,512,1024]))
 assert len({r[0] for r in rows})==len(rows)
 return rows

ANALYSIS=r'''
def ablate_summarize(ranks,label,revision,sizes):
 import collections,math,statistics
 assert sorted(r['rank'] for r in ranks)==list(range(64))
 assert all(r['revision']==revision and r['label']==label for r in ranks)
 rows=[]
 for j,bs in enumerate(sizes):
  cases=[r['cases'][j] for r in ranks]
  assert all(c['bs']==bs and c['correctness'] and c['bitwise_reference'] for c in cases)
  if label.startswith('meta_subtimer'):
   assert all(c['meta_calls']==2 for c in cases)
   names=['stage','send_cnt','send_meta','recv_cnt','barrier','total']
   values=[v for r in ranks for v in r['meta_subtimer'] if v['bs']==bs];assert len(values)==128
   by_call=[]
   for ordinal in [0,1]:
    chosen=[v for v in values if v['ordinal_within_rank_bs']==ordinal];assert len(chosen)==64 and len({v['rank'] for v in chosen})==64
    by_call.append({'ordinal_within_rank_bs':ordinal,'samples':64,'cycles':{n:{'min':min(v[n] for v in chosen),'median':statistics.median(v[n] for v in chosen),'max':max(v[n] for v in chosen)} for n in names}})
   rows.append({'label':label,'revision':revision,'bs':bs,'ranks':64,'correctness':True,'bitwise_reference':True,'meta_samples':128,'meta_cycles':{n:{'min':min(v[n] for v in values),'median':statistics.median(v[n] for v in values),'max':max(v[n] for v in values)} for n in names},'meta_by_call':by_call})
   continue
  assert all(len(c['samples_us'])==30 and c['references']==cases[0]['references'] and c['continuous_checks']==32 and c['batch_calls']==20 for c in cases)
  maxima=[max(c['samples_us'][k] for c in cases) for k in range(30)]
  assert all(math.isfinite(v) and v>0 for v in maxima)
  ordered=sorted(maxima);q=.95*(len(ordered)-1)
  rank_p50={r['rank']:statistics.median(r['cases'][j]['samples_us']) for r in ranks}
  worst=collections.Counter(max(ranks,key=lambda r:r['cases'][j]['samples_us'][k])['rank'] for k in range(30))
  rows.append({'label':label,'revision':revision,'bs':bs,'capacity':1024 if bs>512 else 512,'ranks':64,'samples':30,'p50_us':statistics.median(maxima),'p95_us':ordered[int(q)]+(q-int(q))*(ordered[math.ceil(q)]-ordered[int(q)]),'correctness':True,'max_diff':max(c['max_diff'] for c in cases),'bitwise_reference':True,'continuous_checks_per_rank':32,'batch_calls':20,'batch_mean_max_rank_us':max(c['batch_mean_us'] for c in cases),'rank_p50_us':rank_p50,'rank_median_p50_us':statistics.median(rank_p50.values()),'node0_rank456_p50_us':{rank:rank_p50[rank] for rank in [4,5,6]},'worst_rank_counts':dict(worst.most_common())})
 return rows
'''

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def configure():
 module=load('ablate_early_base',Path(__file__).resolve().parents[1]/'early_shared/run.py');runner=module.configure()
 needle="str(root/'worker_early_shared.py')";assert runner.engine.SUPERVISOR.count(needle)==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace(needle,"str(root/'worker_ablate.py')")
 needle='if owned():cleanup()';assert runner.engine.SUPERVISOR.count(needle)==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace(needle,'for _cleanup_round in range(3):\n  if not owned():break\n  cleanup()')
 needle=" for row in rows:row['meta_subtimer']=[v for v in events if v['rank']==row['rank']]";assert runner.engine.COLLECT.count(needle)==1
 runner.engine.COLLECT=runner.engine.COLLECT.replace(needle,needle+"\n for row in rows:\n  for bs in [32,64]:\n   selected=[v for v in row['meta_subtimer'] if v['bs']==bs];assert len(selected)==2\n   for ordinal,value in enumerate(selected):value['ordinal_within_rank_bs']=ordinal")
 original=runner.jump_source
 def jump():
  code=original();needle="root='/dev/shm/early-shared-e5b6781b-node'+str(i);cfg=";assert code.count(needle)==1
  code=code.replace(needle,"root='/dev/shm/bs1024-ablate-e5b6781b-node'+str(i);cfg=")
  code=code.replace("'/tmp/early-shared-e5b6781b-run'","'/tmp/bs1024-ablate-e5b6781b-run'")
  assert code.count('stable=0;polls=0')==1 and code.count('if stable>=2:break')==1
  code=code.replace('stable=0;polls=0','stable=0;polls=0;idle_since=None')
  needle=" if snapshot.get('safe_to_use'):stable+=1\n else:stable=0";assert code.count(needle)==1
  code=code.replace(needle," if snapshot.get('safe_to_use'):\n  stable+=1\n  if idle_since is None:idle_since=time.monotonic()\n else:stable=0;idle_since=None")
  code=code.replace('if stable>=2:break','if stable>=3 and idle_since is not None and time.monotonic()-idle_since>=10:break')
  code=code.replace("'idle_wait_budget_seconds':3600","'stable_idle_seconds':10,'idle_wait_budget_seconds':3600")
  needle="   report['results'].extend(summarize_group(all_ranks,label,sha,current_sizes))";assert code.count(needle)==1
  code=code.replace(needle,"   report['results'].extend(ablate_summarize(all_ranks,label,sha,current_sizes))")
  needle="report={'batch':BATCH";assert code.count(needle)==1
  code=code.replace(needle,ANALYSIS+'\n'+needle)
  compile(code,'ablate-controller','exec');return code
 runner.jump_source=jump;return runner

def invoke(args,code,timeout,run=None):
 compile(code,'ablate-remote','exec');command='python3 -' if run is None else shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+run,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
 with tempfile.TemporaryFile() as f:
  f.write(code.encode());f.seek(0);return json.loads(run_jump(args,command,input_file=f,timeout=timeout))

def compact(report):
 rows=[]
 for row in report['results']:
  r={k:v for k,v in row.items() if k not in ['rank_p50_us','experiment_env']}
  if report['phase']==3:
   selected=['variant','bs','p50_us','p95_us','correctness','max_diff','bitwise_reference','batch_mean_max_rank_us','rank_median_p50_us']
   if row['bs']==1024:selected+=['node0_rank456_p50_us','worst_rank_counts']
   r={k:v for k,v in r.items() if k in selected}
  if 'worst_rank_counts' in r:r['worst_rank_counts']=dict(list(r['worst_rank_counts'].items())[:8])
  rows.append(r)
 return {'state':report['state'],'revision':REV,'phase':report['phase'],'variant_configs':{r['variant']:r.get('experiment_env',{}) for r in report['results']},'results':rows,'completed_variants':report['completed_variants'],'attempt_count':len(report['attempts']),'last_attempts':report['attempts'][-10:],'all_completed_owned_remaining_zero':all(n.get('owned_remaining')==0 for w in report['completed_workers'] for n in w['nodes'])}

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text());phase=args['phase'];assert phase in [1,2,3]
 root=Path.cwd();prepared=json.loads((root/'bs1024-ablate-deploy.json').read_text());assert prepared['ready'] and len(prepared['nodes'])==8
 marker=root/'bs1024-ablate-paused.json'
 if marker.is_file():assert json.loads(marker.read_text()).get('resume_authorized') and not json.loads(marker.read_text()).get('paused'),'USER_PAUSED_NO_NPU_AUTHORIZATION'
 assert all(n['references_verified'] and len(n['packages'])==3 for n in prepared['nodes'])
 if phase in [2,3]:
  prior=json.loads((root/'bs1024-ablate-phase1-full.json').read_text());assert prior['state']=='BATCH_COMPLETE' and all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in prior['completed_workers'] for n in w['nodes'])
 for other in [1,2,3]:
  if other==phase:continue
  p=root/f'bs1024-ablate-phase{other}-full.json'
  if p.is_file():assert json.loads(p.read_text())['state'] in ['BATCH_COMPLETE','WAITING_IDLE_WINDOW_ENDED','AUTO_BUDGET_ENDED'],'OTHER_PHASE_NOT_TERMINAL'
 generation=args.get('resume_generation',0);assert generation in [0,1,2]
 previous=None
 if generation:assert phase in [2,3]
 if generation and phase==2:
  for task in ['bs1024-ablate-phase2','bs1024-ablate-phase3']:
   driver=json.loads((root/'runs'/task/str(generation)/'execution/execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==1,'PRIOR_DRIVER_NOT_TERMINAL'
  previous=json.loads((root/'bs1024-ablate-phase2-full.json').read_text())
  expected=['Base_small'] if generation==1 else ['Base_small','B_lookahead1','B_lookahead0']
  assert previous['completed_variants']==expected and len(previous['results'])==len(expected)*2
  assert sorted((r['variant'],r['bs']) for r in previous['results'])==sorted((name,bs) for name in expected for bs in [32,64])
  assert all(r['revision']==REV and r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 for r in previous['results'])
  assert len(previous['completed_workers'])==len(expected) and all(len(w['nodes'])==8 and all(n['rc']==0 and n['owned_remaining']==0 for n in w['nodes']) for w in previous['completed_workers'])
  expected_run='bs1024-ablate-e5b6781b-20261215-p2-a6' if generation==1 else 'bs1024-ablate-e5b6781b-20261215-p2-resume1-a10'
  assert previous['last_run_id']==expected_run and previous['last_attempt']['run_id']==previous['last_run_id']
  if generation==2:
   assert previous['state']=='AUTO_BUDGET_ENDED' and previous['last_attempt']['state']=='BATCH_COMPLETE'
   assert previous['last_attempt']['workers']==[previous['completed_workers'][-1]]
  details=json.loads((root/'bs1024-ablate-phase2-diagnostic.json').read_text());assert details['read_only'] and not details['tests_started'] and details['last_run_id']==previous['last_run_id']
 if generation and phase==3:
  assert generation==1
  driver=json.loads((root/'runs/bs1024-ablate-phase3/3/execution/execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==1,'PRIOR_DRIVER_NOT_TERMINAL'
  driver=json.loads((root/'runs/bs1024-ablate-phase2/3/execution/execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==0,'PHASE2_NOT_SUCCESSFUL'
  previous=json.loads((root/'bs1024-ablate-phase3-full.json').read_text())
  assert previous['state']=='WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
  expected=['Base_scan','A5_priority','A5_priority_no_stagger','A5_priority_no_early']
  groups=matrix(phase,args);assert [g[0] for g in groups]==expected+['A5_rowwise_control']
  assert previous['completed_variants']==expected and len(previous['results'])==24
  assert sorted((r['variant'],r['bs']) for r in previous['results'])==sorted((name,bs) for name in expected for bs in [32,64,128,256,512,1024])
  configs={g[0]:g[3] for g in groups}
  assert all(r['revision']==REV and r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['experiment_env']==configs[r['variant']] for r in previous['results'])
  assert len(previous['completed_workers'])==4 and all(len(w['nodes'])==8 and all(n['rc']==0 and n['owned_remaining']==0 for n in w['nodes']) for w in previous['completed_workers'])
  assert previous['last_run_id']=='bs1024-ablate-e5b6781b-20261215-p3-a6' and previous['last_attempt']['run_id']==previous['last_run_id']
  details=json.loads((root/'bs1024-ablate-phase3-diagnostic.json').read_text());assert details['read_only'] and not details['tests_started'] and details['last_run_id']==previous['last_run_id']
 suffix='-resume'+str(generation) if generation else ''
 groups=matrix(phase,args);audit=root/f'bs1024-ablate-phase{phase}{suffix}-audit';audit.mkdir(exist_ok=True);assert not(audit/'initial.json').exists(),'PHASE_ALREADY_ATTEMPTED_INSPECT_STATE'
 (audit/'initial.json').write_text(json.dumps({'revision':REV,'matrix':groups,'worker_sha256':prepared['nodes'][0]['worker_sha256']}))
 runner=configure();base_jump=runner.jump_source;guard=load('ablate_init_guard',Path(__file__).resolve().parents[1]/'early_shared/auto3.py')
 guard.CLASSIFIER=Path(__file__).with_name('init_guard.py').read_text()
 if previous and generation==1:
  last=previous['last_attempt'];prior_label='B_lookahead1_p2_a6' if phase==2 else 'A5_rowwise_control_p3_a6';assert guard.assert_clean_external(last)==prior_label
  external_nodes=[n['node'] for w in last['workers'] for n in w['nodes'] if 'external' in n.get('interference',[])]
  code='RUN='+repr(last['run_id'])+'\nLABEL='+repr(prior_label)+'\nEXTERNAL_NODES='+repr(external_nodes)+'\nCLASSIFIER='+repr(guard.CLASSIFIER)+'\n'+guard.LOG_CHECK
  diagnostic=invoke(args,code,45);(audit/'prior-interruption-log-check.json').write_text(json.dumps(diagnostic))
  assert len(diagnostic['nodes'])==8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in diagnostic['nodes']),'PRIOR_ERROR_NOT_CONFIRMED_RETRYABLE'
 if previous:(audit/('previous-phase'+str(phase)+'.json')).write_text(json.dumps(previous))
 results=list(previous['results']) if previous else [];workers=list(previous['completed_workers']) if previous else [];attempts=list(previous['attempts']) if previous else [];complete=set(previous['completed_variants']) if previous else set();deadline=time.monotonic()+3600
 report={'state':'WAITING_IDLE','phase':phase,'revision':REV,'results':results,'completed_workers':workers,'attempts':attempts,'completed_variants':[]}
 def save(state,run=None):
  report.update(state=state,completed_variants=[g[0] for g in groups if g[0] in complete])
  if run:report['last_run_id']=run
  (root/f'bs1024-ablate-phase{phase}-full.json').write_text(json.dumps(report));encoded=json.dumps(compact(report),separators=(',',':'));assert len(encoded.encode())<16000
  (root/f'bs1024-ablate-phase{phase}-summary.json').write_text(encoded);return encoded
 save('WAITING_IDLE')
 for attempt in range(1,40):
  pending=[r for r in groups if r[0] not in complete]
  if not pending:print(save('BATCH_COMPLETE'));return
  budget=int(deadline-time.monotonic())
  if budget<10:break
  variant,kind,sha,env,sizes=pending[0];label=variant+'_p'+str(phase)+(('_resume'+str(generation)) if generation else '')+'_a'+str(attempt);run='bs1024-ablate-e5b6781b-20261215-p'+str(phase)+suffix+'-a'+str(attempt)
  runner.MATRIX.clear();runner.MATRIX[1]=[(label,kind,sha,env)]
  def jump():
   code=base_jump();assert code.count('deadline=wait_started+3600')==1
   code=code.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
   needle='current_sizes=[64] if BATCH==3 else [32,64] if BATCH==4 else [32,64,128,256,512,1024]';assert code.count(needle)==1
   code=code.replace(needle,'current_sizes='+repr(sizes)).replace('49700+BATCH*10+number',str(50600+generation*600+phase*50+attempt))
   compile(code,'ablate-attempt','exec');return code
  runner.jump_source=jump;code='BATCH=1\nRUN_ID='+repr(run)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
  (audit/'active.json').write_text(json.dumps({'run_id':run,'label':label,'variant':variant,'attempt':attempt}))
  current=invoke(args,code,min(4250,budget+640),run);assert current['run_id']==run
  (audit/(run+'.json')).write_text(json.dumps(current));report['last_attempt']=current
  attempts.append({'attempt':attempt,'variant':variant,'run_id':run,'state':current['state'],'idle_wait_seconds':current.get('idle_wait_seconds'),'npu_window_seconds':current.get('npu_window_seconds')});save(current['state'],run)
  if current['state']=='BATCH_COMPLETE':
   assert len(current['workers'])==1 and len(current['workers'][0]['nodes'])==8 and all(n.get('rc')==0 and n.get('owned_remaining')==0 for n in current['workers'][0]['nodes'])
   assert sorted(r['bs'] for r in current['results'])==sorted(sizes)
   for row in current['results']:assert row['correctness'] and row['bitwise_reference'];row.update(variant=variant,experiment_env=env)
   results.extend(current['results']);workers.extend(current['workers']);complete.add(variant);save('CONTINUING',run);continue
  if current['state']=='WAITING_IDLE_WINDOW_ENDED':print(save(current['state'],run));return
  if current['state']=='FRESH_GATE_NOT_IDLE':continue
  assert guard.assert_clean_external(current)==label
  external_nodes=[n['node'] for w in current['workers'] for n in w['nodes'] if 'external' in n.get('interference',[])]
  code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nEXTERNAL_NODES='+repr(external_nodes)+'\nCLASSIFIER='+repr(guard.CLASSIFIER)+'\n'+guard.LOG_CHECK
  diagnostic=invoke(args,code,45);(audit/(run+'-logs.json')).write_text(json.dumps(diagnostic))
  assert len(diagnostic['nodes'])==8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in diagnostic['nodes']),'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
  save('WAITING_IDLE_AFTER_EXTERNAL',run)
  if deadline-time.monotonic()>60:time.sleep(60)
 print(save('AUTO_BUDGET_ENDED'));raise SystemExit(1)
if __name__=='__main__':main()
