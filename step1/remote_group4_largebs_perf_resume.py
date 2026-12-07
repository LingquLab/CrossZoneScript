"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);scripts=Path(__file__).resolve().parent
assert cfg['host']=='90.90.93.81' and cfg['revision']=='b6d6e58ae91989b124950cb529e9f79d25f50dea'
run=root/('group4-largebs-perf-resume-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+5400
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],results={},build_reexecuted=False)
def save():(run/'receipt.json').write_text(json.dumps(r,indent=2))
def await_idle(label):
 # User instruction2026-12-07: observe occupancy only; never signal occupants.
 while True:
  state=check_cards_idle()
  (run/(label+'-admission.json')).write_text(json.dumps(state))
  if state['idle16']:
   if r.get('status')=='WAITING_FOR_IDLE':
    r['status']='RUNNING';r.pop('waiting_before',None);save()
   return state
  if state.get('ok')!=16:raise RuntimeError('Host health not ready; no next phase launched')
  r.setdefault('waited_before',{})[label]=dict(ok=state.get('ok'),busy=state.get('busy'))
  r.update(status='WAITING_FOR_IDLE',waiting_before=label);save()
  remaining=deadline-time.monotonic()
  if remaining<=30:raise RuntimeError('Admission wait budget ended; resume from saved state without replay')
  time.sleep(min(15,remaining-20))
def owned(label,args,env,timeout=800):
 r.update(phase=label,status='RUNNING');r.pop('waiting_before',None);save()
 remaining=deadline-time.monotonic();assert remaining>30,'Ablation time budget exhausted before launch'
 with (run/(label+'.log')).open('w') as f:
  p=subprocess.Popen([str(a) for a in args],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
  try:rc=p.wait(timeout=min(timeout,remaining-15))
  except subprocess.TimeoutExpired:
   r.update(status='RUNNING_AFTER_TIMEOUT',owned_pgid=p.pid)
   save()
   raise RuntimeError('Owned worker still running; no signal sent; inspect status before continuation')
 r['device_exit_code']=rc
 if rc:
  lines=(run/(label+'.log')).read_text(errors='replace').splitlines()
  selected=[s[:200] for s in lines if re.search('error:|AssertionError|RuntimeError|ValueError|TypeError',s)][:4]
  hits=[i for i,s in enumerate(lines) if 'terminated with the following error' in s]
  if hits:selected += [s[:160] for s in lines[hits[-1]:][-14:]]
  r['first_errors']=[]
  for s in selected:
   if len(json.dumps(r['first_errors']+[s]).encode())>1300:break
   r['first_errors'].append(s)
 assert rc==0,'Phase failed; preserve saved evidence: '+label
 await_idle('post_'+label)
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4_fast',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_GROUP4_FAST_FM_CORES='21',DEEPEP_UBX_EP16_GROUP4_FAST_PLAN_MASK='3',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_GROUP4_FAST_TIGHT_PROBE='1',DEEPEP_UBX_EP16_GROUP4_FAST_OUTPUT_SLOTS='6',DEEPEP_UBX_EP16_GROUP4_FAST_SAMEPLANE='0',DEEPEP_UBX_EP16_GROUP4_FAST_DISPATCH_MASK='0',DEEPEP_UBX_EP16_GROUP4_FAST_MAX_BS='512',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 # Recovery must establish old gate termination before any new test.
 for prior_run in sorted(root.glob('group4-largebs-gate-*')):
  receipt=json.loads((prior_run/'receipt.json').read_text());assert receipt['status']=='FAIL' and receipt.get('phase')=='large_smoke' and not receipt.get('results')
 ancestors={os.getpid()};parent=os.getppid()
 while parent>1 and parent not in ancestors:
  ancestors.add(parent)
  try:parent=int(next(s.split()[1] for s in (Path('/proc')/str(parent)/'status').read_text().splitlines() if s.startswith('PPid:')))
  except (FileNotFoundError,StopIteration):break
 for proc in Path('/proc').iterdir():
  if not proc.name.isdigit() or int(proc.name) in ancestors:continue
  try:command=(proc/'cmdline').read_bytes()
  except (FileNotFoundError,ProcessLookupError):continue
  assert str(root).encode() not in command,'Prior large-BS process remains; no launch'
 build=json.loads((root/'build-result.json').read_text());assert build['status']=='BUILD_AND_CPU_IMPORT_PASS'
 assert build['wheel_sha256']=='fe1f2ef1ab8b8981f7531af8beb1063bcfde154744ad7f10b301b6326e8adfef'
 r['wheel_sha256']=build['wheel_sha256']
 r['prior_bootstrap']={}
 for old in root.glob('group4-largebs-gate-*'):
  log=old/'large_smoke.log'
  if log.exists():
   lines=log.read_text(errors='replace').splitlines();r['prior_bootstrap'][old.name]={'store_ready_lines':sum('[HOST_STORE]' in s for s in lines),'log_lines':len(lines)}
 r.update(pre=await_idle('pre'),fm_cores=21,model_accuracy_status='UNASSESSED')
 r.update(scope='real_dispatch_then_combine',max_bs=512,dispatch_mask=0,columns=['slow_mean','med_mean','slow_p99','tail10_slow_mean'])
 # Resolve C2 prior effects before any device launch. Never signal a prior worker.
 prior=Path('/root/deepep-build-validation/ubx-ep16-group4-defer-clear-92db177-host81-v1')
 r['prior_c2']=[]
 old_processes=0
 for proc in Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:command=(proc/'cmdline').read_bytes()
  except (FileNotFoundError,ProcessLookupError):continue
  if str(prior).encode() in command:old_processes+=1
 r['prior_c2_processes']=old_processes
 assert old_processes==0,'Prior C2 processes still present; no new device launch'
 for old in sorted(prior.glob('group4-defer-gate-*')):
  evidence={'run':old.name};receipt=old/'receipt.json';active=old/'active.json'
  if receipt.exists():
   d=json.loads(receipt.read_text());evidence.update({k:d[k] for k in ('status','phase','device_exit_code') if k in d})
  if active.exists():
   d=json.loads(active.read_text());pid=d.get('pgid',d.get('pid'));proc=Path('/proc')/str(pid)
   evidence['process_exists']=proc.exists()
   if proc.exists():
    command=(proc/'cmdline').read_bytes();owned_process=str(prior).encode() in command
    evidence['references_root']=owned_process
    assert not owned_process,'Prior C2 worker still active; no new device launch'
  r['prior_c2'].append(evidence)
 save()
 previous=root/'group4-largebs-resume-1796644039475582159'/'receipt.json'
 d=json.loads(previous.read_text());assert d['status']=='FAIL' and d['phase']=='baseline128' and not d['results']
 assert d['verification']['large_smoke']['status']=='EXACT_PASS' and d['verification']['large_smoke']['cases']==4
 assert d['verification']['large_full']['status']=='EXACT_PASS' and d['verification']['large_full']['cases']==27
 r.update(verification=d['verification'],correctness_reexecuted=False,previous_receipt=str(previous),clock_align_interval_us=1000,profiler_ready_before_reanchor=True,dispatch_lead_us=2000000)
 save()
 # Original capacity128 BS128 bridge, then the capacity512 full batch kernels.
 for label,max_bs,batches in [('baseline128',128,['128']),('large512',512,['128','256','512'])]:
  await_idle(label);out=run/(label+'.json');variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_MAX_BS=str(max_bs))
  owned(label,[py,scripts/'npu_group4_largebs_bench.py','--seed','1','--batches',*batches,'--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31821','--shmem-endpoint','tcp://127.0.0.1:31822'],variant,1500)
  d=json.loads(out.read_text());assert set(d)=={'v2_bs'+x for x in batches};r['results'][label]={}
  for case,v in d.items():
   assert v['profiler_ready_before_reanchor'] and v['clock_align_interval_us']==1000
   assert v['max_bs']==max_bs and v['clock_records_verified']==44800 and v['max_abs']==0 and v['seed']==1
   r['results'][label][case]=[v[k] for k in r['columns']]
  if label=='large512':
   r['model_error']={}
   for case,v in d.items():
    errors=v['model_error_ranks'];r['model_error'][case]={k:(min(e[k] for e in errors) if k=='min_cosine' else max(e[k] for e in errors)) for k in ('max_abs','max_relative_nonzero','min_cosine')}
  save()
 # Same profiler-ready graph harness; official ST parses and validates wait->Dispatch task order.
 label='dispatch_large';await_idle(label);out=run/(label+'.json')
 owned(label,[py,scripts/'npu_group4_largebs_bench.py','--operation','dispatch','--seed','1','--batches','128','256','512','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31811','--shmem-endpoint','tcp://127.0.0.1:31812'],env,1500)
 d=json.loads(out.read_text());assert set(d)=={'dispatch_bs128','dispatch_bs256','dispatch_bs512'}
 r['dispatch']={}
 for case,v in d.items():
  assert v['operation']=='dispatch' and v['clock_records_verified']==44800 and v['profiler_ready_before_reanchor'] and v['clock_align_interval_us']==1000
  r['dispatch'][case.split('bs')[-1]]=[v[k] for k in r['columns']]
 r['dispatch_columns']=r['columns'];save()
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save()
fields=('status','phase','run','revision','host','cann','pre','post','wheel_sha256','scope','max_bs','dispatch_mask','fm_cores','results','verification','columns','dispatch','dispatch_columns','model_accuracy_status','model_error','build_reexecuted','correctness_reexecuted','clock_align_interval_us','profiler_ready_before_reanchor','error','waiting_before','owned_pgid')
compact={k:r[k] for k in fields if k in r}
if 'previous_receipt' in r:compact['correctness_evidence_run']=Path(r['previous_receipt']).parent.name
out=json.dumps(compact,ensure_ascii=True,separators=(',',':'))
if len(out.encode())>=2800:
 compact.pop('model_error',None);out=json.dumps(compact,ensure_ascii=True,separators=(',',':'))
assert len(out.encode())<2800
print(out)
sys.exit(0 if r['status']=='PASS' else 1)
