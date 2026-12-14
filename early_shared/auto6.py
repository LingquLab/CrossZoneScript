"""Continue candidate measurements after verified external interference; one hour total budget."""
import argparse,importlib.util,json,shlex,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
OLD_RUN='early-shared-e5b6781b-20261214-1'
REV='524098d74c98d18084fd71edb0d665190b5e0f45'
CLASSIFIER='"""Accept only documented HCCL rank-loss errors after external interruption."""\nimport re\n\ndef classify(text,plog,external_nodes,rank_records):\n signals=[p for p in [\'Traceback (most recent call last)\',\'AssertionError:\', \'RuntimeError:\', \': error:\', \'Segmentation fault\',\'CONTINUOUS_OUTPUT_MISMATCH\',\'REFERENCE_NOT_BITWISE_EQUAL\',\'DRAIN_CALL_OUTPUT_MISMATCH\'] if p in text]\n if not signals:return {\'error_signals\':signals,\'safe_interrupted_init\':False}\n runtime=[line.strip() for line in text.splitlines() if line.strip().startswith(\'RuntimeError:\')]\n forbidden=re.search(r\'AssertionError:|(?:ValueError|TypeError|NameError|KeyError|OSError|ImportError|ModuleNotFoundError):|: error:|Segmentation fault|MISMATCH|TIMER_OUTPUT_CHANGED\',text)\n if rank_records or forbidden or not runtime or not all(\'hcclCommInitRootInfoConfig(\' in line and \'error code is 1 (parameter error)\' in line for line in runtime):return {\'error_signals\':signals,\'safe_interrupted_init\':False}\n if \'in __init__\' not in text or \'get_hccl_comm_name\' not in text:return {\'error_signals\':signals,\'safe_interrupted_init\':False}\n missing=[]\n for match in re.findall(r\'failedRankIdList\\[([0-9,\\-]+)\\]\',plog):\n  for part in match.split(\',\'):\n   ends=part.split(\'-\')\n   if len(ends)==1:missing.append(int(ends[0]))\n   elif len(ends)==2 and 0<=int(ends[0])<=int(ends[1])<64:missing.extend(range(int(ends[0]),int(ends[1])+1))\n   else:return {\'error_signals\':signals,\'safe_interrupted_init\':False}\n mismatch=re.search(r\'rank_count\\[(\\d+)\\] does not match rankSize_\\[64\\]\',plog)\n safe=bool(missing and mismatch and 0<int(mismatch.group(1))<64 and all(0<=rank<64 and rank//8 in external_nodes for rank in missing))\n return {\'error_signals\':signals,\'safe_interrupted_init\':safe,\'missing_rank_count\':len(set(missing)),\'missing_nodes\':sorted({r//8 for r in missing})}\n'
LOG_CHECK='CPU="\\nimport json,pathlib,re\\nexec(CLASSIFIER)\\nbase=pathlib.Path(\'/dev/shm\')/(RUN+\'-node\'+str(NODE))/LABEL\\np=base/\'worker.log\'\\nif not p.is_file():print(json.dumps({\'node\':NODE,\'known\':False}));raise SystemExit(0)\\nwith p.open(\'rb\') as f:f.seek(max(0,p.stat().st_size-96000));text=f.read().decode(\'utf-8\',errors=\'replace\')\\npids=set(re.findall(r\'PID:(\\\\d+)\',text));plog=\'\'\\nfor pid in sorted(pids)[:8]:\\n for directory in [\'/root/ascend/log/debug/plog\',\'/root/ascend/log/run/plog\']:\\n  for path in sorted(pathlib.Path(directory).glob(\'plog-\'+pid+\'*\'))[-4:]:\\n   if path.is_file():\\n    with path.open(\'rb\') as f:f.seek(max(0,path.stat().st_size-131072));plog+=f.read().decode(\'utf-8\',errors=\'replace\')\\nrecords=len(list(base.glob(\'rank*.json\')));result=classify(text,plog,EXTERNAL_NODES,records)\\nresult.update(node=NODE,known=True,log_bytes=p.stat().st_size,rank_records=records)\\nprint(json.dumps(result))\\n"\n\nimport concurrent.futures,json,subprocess\ndef one(node):\n code=\'RUN=\'+repr(RUN)+\'\\nLABEL=\'+repr(LABEL)+\'\\nNODE=\'+str(node)+\'\\nEXTERNAL_NODES=\'+repr(EXTERNAL_NODES)+\'\\nCLASSIFIER=\'+repr(CLASSIFIER)+\'\\n\'+CPU\n try:\n  p=subprocess.run([\'ssh\',\'-T\',\'-o\',\'BatchMode=yes\',\'-o\',\'ConnectTimeout=8\',\'root@7.248.102.\'+str(57+node),\'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -\'],input=code,text=True,capture_output=True,timeout=30)\n  return json.loads(p.stdout) if p.returncode==0 else {\'node\':node,\'known\':False}\n except Exception:return {\'node\':node,\'known\':False}\nwith concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))\nprint(json.dumps({\'nodes\':nodes}))\n'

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
  if r.get('variant') not in ['main_late','pull4_late','early_default_anchor']:continue
  row={k:r[k] for k in ['variant','label','revision','bs','capacity','p50_us','p95_us','correctness','bitwise_reference','max_diff','batch_mean_max_rank_us','meta_samples','meta_cycles'] if k in r}
  if 'timer1' in r:
   t=r['timer1'];row['timer1']={k:t[k] for k in ['critical_rank','global_kernel_span_us','max_clock_error_bound_us','six_sections_us']}
   names=['AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_SHARED_GMM2_ISSUE','AIV_COMBINE_CQE_WAIT','AIV_FINAL_REDUCE_POLL','AIC_END_SYNC','AIV_OUTPUT_SYNC']
   row['timer1']['family_medians_us']={name:t['families_all_ranks'][name]['rank_median_max_lane_sum_us'] for name in names if name in t['families_all_ranks']}
  rows.append(row)
 return {'state':report['state'],'revision':REV,'results':rows,'attempts':report['attempts'],'completed_variants':report['completed_variants'],'last_run_id':report.get('last_run_id'),'all_completed_owned_remaining_zero':all(n.get('owned_remaining')==0 for w in report['completed_workers'] for n in w['nodes'])}

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 root=Path.cwd();previous=json.loads((root/'early-shared-auto5-full.json').read_text())
 driver=json.loads((root/'runs/early-shared-auto5/1/execution/execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==0
 assert previous['state']=='BATCH_COMPLETE' and previous['completed_variants']==['early_default','lookahead1','lookahead0','nz64','meta_subtimer']
 assert len(previous['results'])==21 and all(r['correctness'] and r['bitwise_reference'] for r in previous['results'])
 assert len(previous['completed_workers'])==5 and all(len(w['nodes'])==8 and all(n.get('rc')==0 and n.get('owned_remaining')==0 for n in w['nodes']) for w in previous['completed_workers'])
 prepared=json.loads((root/'early-shared-baselines-prepare.json').read_text());assert prepared['ready'] and not prepared['npu_started'] and len(prepared['nodes'])==8
 module=load('early_auto_base',Path(__file__).with_name('run.py'));runner=module.configure()
 old=load('early_retry_log_guard',Path(__file__).resolve().parents[1]/'startup_opt/wait_retry.py')
 audit=root/'early-shared-auto6';audit.mkdir(exist_ok=True);guard=audit/'initial.json';assert not guard.exists(),'AUTO_ALREADY_STARTED_INSPECT_STATE'
 guard.write_text(json.dumps(previous))
 def logs(run,label,current):
  external_nodes=[n['node'] for w in current['workers'] for n in w['nodes'] if 'external' in n.get('interference',[])]
  code='RUN='+repr(run)+'\nLABEL='+repr(label)+'\nEXTERNAL_NODES='+repr(external_nodes)+'\nCLASSIFIER='+repr(CLASSIFIER)+'\n'+LOG_CHECK
  d=invoke(args,code,45);(audit/(run+'-'+label+'-logs.json')).write_text(json.dumps(d))
  assert len(d['nodes'])==8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in d['nodes']),'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
 deployment=json.loads((root/'early-shared-deploy-report.json').read_text());assert deployment['ready'] and len(deployment['nodes'])==8
 assert all(n['revision']==REV and n['binary_sha256']=='17a56952d49fab290a19a2e7069a3c1e16db06d9a0188d2646221adcf6e4d1f2' and n['worker_sha256']=='2e18ecd4e62592a448aa262753913c96bc77cc4d90d28fcb63d0afed3b898bca' for n in deployment['nodes'])
 matrix=list(runner.MATRIX[1])+list(runner.MATRIX[2])+list(runner.MATRIX[3])+list(runner.MATRIX[4]);assert [r[0] for r in matrix]==['early_default','lookahead1','lookahead0','nz64','meta_subtimer']
 matrix += [('main_late','main','d488218ad678a81497a6422849d03894a1886b1c',{}),('pull4_late','pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6',{}),('early_default_anchor','candidate',REV,{'DG_EARLY_SHARED_L2':'1','DG_L1_LOOKAHEAD':'2','DG_INTERLEAVE_NZ_MAX_TOKENS':'32','DG_META_SUBTIMER':'0'})]
 assert runner.engine.SUPERVISOR.count('if owned():cleanup()')==1
 runner.engine.SUPERVISOR=runner.engine.SUPERVISOR.replace('if owned():cleanup()', 'for _cleanup_round in range(3):\n  if not owned():break\n  cleanup()')
 base_jump=runner.jump_source;results=list(previous['results']);completed_workers=list(previous['completed_workers']);attempts=[];completed=set(previous['completed_variants']);deadline=time.monotonic()+3600
 assert completed=={'early_default','lookahead1','lookahead0','nz64','meta_subtimer'} and len(results)==21 and len(completed_workers)==5,'UNEXPECTED_PRESERVED_RESULTS'
 report={'state':'WAITING_IDLE','results':results,'completed_workers':completed_workers,'attempts':attempts,'completed_variants':[]}
 def save(state,last_run=None):
  report.update(state=state,completed_variants=[r[0] for r in matrix if r[0] in completed])
  if last_run:report['last_run_id']=last_run
  (root/'early-shared-auto6-full.json').write_text(json.dumps(report))
  encoded=json.dumps(compact(report),separators=(',',':'));assert len(encoded.encode())<16000,'SHORT_OUTPUT_LIMIT'
  (root/'early-shared-auto6-summary.json').write_text(encoded)
  return encoded
 save('WAITING_IDLE')
 for attempt in range(1,34):
  pending=[r for r in matrix if r[0] not in completed]
  if not pending:print(save('BATCH_COMPLETE'));return
  budget=int(deadline-time.monotonic())
  if budget<10:break
  variant,kind,sha,env=pending[0];label=variant+'_auto6_attempt'+str(attempt)
  run='early-shared-e5b6781b-20261214-resume6-a'+str(attempt)
  runner.MATRIX[1]=[(label,kind,sha,env)]
  def jump():
   code=base_jump();assert code.count('deadline=wait_started+3600')==1
   assert code.count('if stable>=2:break')==1
   assert code.count('stable=0;polls=0')==1
   code=code.replace('stable=0;polls=0','stable=0;polls=0;idle_since=None')
   needle_idle=" if snapshot.get('safe_to_use'):stable+=1\n else:stable=0"
   assert code.count(needle_idle)==1
   code=code.replace(needle_idle," if snapshot.get('safe_to_use'):\n  stable+=1\n  if idle_since is None:idle_since=time.monotonic()\n else:stable=0;idle_since=None")
   code=code.replace('if stable>=2:break','if stable>=3 and idle_since is not None and time.monotonic()-idle_since>=10:break')
   code=code.replace("'idle_wait_budget_seconds':3600", "'stable_idle_seconds':10,'idle_wait_budget_seconds':3600")
   code=code.replace('deadline=wait_started+3600','deadline=wait_started+'+str(budget)).replace("'idle_wait_budget_seconds':3600","'idle_wait_budget_seconds':"+str(budget))
   needle='current_sizes=[64] if BATCH==3 else [32,64] if BATCH==4 else [32,64,128,256,512,1024]';assert code.count(needle)==1
   sizes=[64] if variant=='nz64' else [32,64] if variant=='meta_subtimer' else [32,64,128,256,512,1024]
   code=code.replace(needle,'current_sizes='+repr(sizes))
   code=code.replace('49700+BATCH*10+number',str(50300+attempt))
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
  logs(run,label,current)
  save('WAITING_IDLE_AFTER_EXTERNAL',run)
  if deadline-time.monotonic()>60:time.sleep(60)
 print(save('AUTO_BUDGET_ENDED'));raise SystemExit(1)
if __name__=='__main__':main()
