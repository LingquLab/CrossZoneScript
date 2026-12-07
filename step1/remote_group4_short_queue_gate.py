"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-short-queue-gate-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+7200
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],results={})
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4_fast',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_GROUP4_FAST_FM_CORES='21',DEEPEP_UBX_EP16_GROUP4_FAST_PLAN_MASK='3',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_GROUP4_FAST_TIGHT_PROBE='1',DEEPEP_UBX_EP16_GROUP4_FAST_OUTPUT_SLOTS='6',DEEPEP_UBX_EP16_GROUP4_FAST_SAMEPLANE='0',DEEPEP_UBX_EP16_GROUP4_FAST_DISPATCH_MASK='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 env.pop('DEEPEP_UBX_EP16_GROUP4_FAST_MAX_BS',None)
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r.update(pre=await_idle('pre'),fm_cores=21,model_accuracy_status='UNASSESSED')
 # No prior large-BS worker may overlap this new small-BS candidate.
 oldroot='/root/deepep-build-validation/ubx-ep16-group4-largebs-b6d6e58-host81-v1'
 for proc in Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:command=(proc/'cmdline').read_bytes()
  except (FileNotFoundError,ProcessLookupError):continue
  assert oldroot.encode() not in command,'Prior large-BS worker remains; no launch'
 r.update(columns=['slow_mean','med_mean','slow_p99','tail10_slow_mean'],config_fields=['direct_wire','lazy_init','inline_weight'],seed=1,clock_align_interval_us=1000,profiler_ready_before_reanchor=True)
 configs=[(0,0,0),(1,0,0),(2,0,0),(0,1,0),(0,0,1),(1,1,0),(2,1,0),(1,0,1),(2,0,1),(0,1,1),(1,1,1),(2,1,1)]
 r['configs']={str(i):list(config) for i,config in enumerate(configs)};save()
 import socket
 for key,(dw,lazy,inline) in r['configs'].items():
  variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_DIRECT_WIRE=str(dw),DEEPEP_UBX_EP16_GROUP4_FAST_LAZY_OUTPUT_INIT=str(lazy),DEEPEP_UBX_EP16_GROUP4_FAST_INLINE_WEIGHT=str(inline))
  for phase,count in [('smoke',4),('full',24)]:
   label='config'+key+'_'+phase;await_idle(label);out=run/(label+'.json')
   with socket.socket() as probe:
    probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
   with socket.socket() as probe:
    probe.bind(('127.0.0.1',0));shmem_port=probe.getsockname()[1]
   assert port!=shmem_port
   testenv=dict(variant,EP16_VERIFY_MASTER_PORT=str(port),EP16_VERIFY_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(shmem_port),EP16_VERIFY_NAMESPACE=run.name+'-'+label)
   owned(label,[py,root/'scripts/npu_group4_short_queue_verify.py','--phase',phase,'--out',out],testenv,900)
   d=json.loads(out.read_text());assert d['status']=='EXACT_PASS' and d['case_count']==count and d['ranks']==16
   r.setdefault('verification',{}).setdefault(key,{})[phase]={'status':d['status'],'cases':count};save()
  label='clock_config'+key;await_idle(label);out=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_group4_short_queue_bench.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31921','--shmem-endpoint','tcp://127.0.0.1:31922'],variant,1200)
  d=json.loads(out.read_text());assert set(d)=={'v2_bs32','v2_bs64','v2_bs128'}
  r['results'][key]={}
  for case,v in d.items():
   assert (v['direct_wire'],v['lazy_init'],v['inline_weight'])==(dw,lazy,inline)
   assert v['fm_cores']==21 and v['plan_mask']==3 and v['dispatch_mask']==0 and v['seed']==1 and v['clock_records_verified']==44800 and v['max_abs']==0
   assert (v['tight_probe'],v['output_slots'],v['sameplane'])==(1,6,0) and v['profiler_ready_before_reanchor'] and v['clock_align_interval_us']==1000
   r['results'][key][case]=[v[k] for k in r['columns']]
  save()
 # Only inline weight changes the Dispatch metadata write path.
 r['dispatch']={}
 for inline in (0,1):
  label='dispatch_inline'+str(inline);await_idle(label);out=run/(label+'.json')
  variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_DIRECT_WIRE='0',DEEPEP_UBX_EP16_GROUP4_FAST_LAZY_OUTPUT_INIT='0',DEEPEP_UBX_EP16_GROUP4_FAST_INLINE_WEIGHT=str(inline))
  owned(label,[py,root/'scripts/npu_group4_short_queue_bench.py','--operation','dispatch','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31911','--shmem-endpoint','tcp://127.0.0.1:31912'],variant,1200)
  d=json.loads(out.read_text());assert set(d)=={'dispatch_bs32','dispatch_bs64','dispatch_bs128'}
  r['dispatch'][str(inline)]={}
  for case,v in d.items():
   assert v['operation']=='dispatch' and v['inline_weight']==inline and v['clock_records_verified']==44800 and v['profiler_ready_before_reanchor']
   r['dispatch'][str(inline)][case]=[v[k] for k in r['columns']]
  save()
 r['best_by_bs']={case:min(r['results'],key=lambda m:r['results'][m][case][0]) for case in ('v2_bs32','v2_bs64','v2_bs128')}
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save()
fields=('status','phase','run','revision','host','cann','pre','post','configs','config_fields','columns','results','dispatch','best_by_bs','model_accuracy_status','error','waiting_before','owned_pgid','seed','clock_align_interval_us','profiler_ready_before_reanchor')
compact={k:r[k] for k in fields if k in r}
compact['results']={key:{case.rsplit('bs',1)[-1]:values for case,values in cases.items()} for key,cases in r.get('results',{}).items()}
compact['dispatch']={key:{case.rsplit('bs',1)[-1]:values for case,values in cases.items()} for key,cases in r.get('dispatch',{}).items()}
compact['verified_configs']=[k for k,v in r.get('verification',{}).items() if len(v)==2 and all(x['status']=='EXACT_PASS' for x in v.values())]
compact['correctness_cases_per_config']=[4,24]
out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<2900;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
