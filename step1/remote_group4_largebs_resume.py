"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);scripts=Path(__file__).resolve().parent
assert cfg['host']=='90.90.93.81' and cfg['revision']=='b6d6e58ae91989b124950cb529e9f79d25f50dea'
run=root/('group4-largebs-resume-'+str(time.time_ns()));run.mkdir()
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
 for phase,count in [('smoke',4),('full',27)]:
  label='large_'+phase;await_idle(label);out=run/(label+'.json')
  import socket
  with socket.socket() as port_probe:
   port_probe.bind(('127.0.0.1',0));port=port_probe.getsockname()[1]
  with socket.socket() as shmem_probe:
   shmem_probe.bind(('127.0.0.1',0));shmem_port=shmem_probe.getsockname()[1]
  assert port!=shmem_port
  r.setdefault('rendezvous',{})[phase]={'master_port':port,'shmem_port':shmem_port,'namespace':run.name+'-'+phase};save()
  variant=dict(env,EP16_VERIFY_MASTER_PORT=str(port),EP16_VERIFY_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(shmem_port),EP16_VERIFY_NAMESPACE=run.name+'-'+phase)
  owned(label,[py,scripts/'npu_group4_largebs_verify.py','--phase',phase,'--out',out],variant,1800)
  d=json.loads(out.read_text());assert d['status']=='EXACT_PASS' and d['case_count']==count and d['ranks']==16
  r.setdefault('verification',{})[label]=dict(status=d['status'],cases=count);save()
 # Original capacity128 BS128 bridge, then the capacity512 full batch kernels.
 for label,max_bs,batches in [('baseline128',128,['128']),('large512',512,['128','256','512'])]:
  await_idle(label);out=run/(label+'.json');variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_MAX_BS=str(max_bs))
  owned(label,[py,scripts/'npu_group4_largebs_bench.py','--seed','1','--batches',*batches,'--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31821','--shmem-endpoint','tcp://127.0.0.1:31822'],variant,1500)
  d=json.loads(out.read_text());assert set(d)=={'v2_bs'+x for x in batches};r['results'][label]={}
  for case,v in d.items():
   assert v['max_bs']==max_bs and v['clock_records_verified']==44800 and v['max_abs']==0 and v['seed']==1
   r['results'][label][case]=[v[k] for k in r['columns']]
  if label=='large512':
   r['model_error']={}
   for case,v in d.items():
    errors=v['model_error_ranks'];r['model_error'][case]={k:(min(e[k] for e in errors) if k=='min_cosine' else max(e[k] for e in errors)) for k in ('max_abs','max_relative_nonzero','min_cosine')}
  save()
 # Separate Dispatch-only official graph benchmark, never include it in Combine timing.
 label='dispatch_large';await_idle(label);out=run/(label+'.json')
 args=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','128','256','512','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','2000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50','--correctness-repeats','1','--seed','1','--route','normal','--master-addr','127.0.0.1','--master-port','31811','--shmem-ip-port','tcp://127.0.0.1:31812','--output-dir',run/(label+'-traces'),'--run-name',label,'--output',out]
 owned(label,args,env,1500)
 d=json.loads(out.read_text());r['dispatch']={}
 for row in d['results']:
  values=row['dispatch'];means=[x['mean_us'] for x in values['ranks']];assert len(means)==16 and min(means)>0
  r['dispatch'][str(row['config']['B'])]=[round(max(means),2),round(sorted(means)[7]/2+sorted(means)[8]/2,2)]
 assert set(r['dispatch'])=={'128','256','512'};r['dispatch_columns']=['slow_mean','med_mean'];save()
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();compact=dict(r);compact.pop('model_errors',None);compact['verification']={k:v['status'] for k,v in r.get('verification',{}).items()};out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<5000;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
