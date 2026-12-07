"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-defer-gate-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+2400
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
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r.update(pre=await_idle('pre'),fm_cores=21,model_accuracy_status='UNASSESSED')
 configs={'0':(0,0),'1':(1,0),'2':(0,1),'3':(1,1)}
 r.update(dispatch_reexecuted=False,dispatch_mask=0,columns=['slow_mean','med_mean','slow_p99','tail10_slow_mean'],config_fields=['final56','defer_clear'],configs=configs)
 for key in ('2','3'):
  f,defer=configs[key];variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_FINAL56=str(f),DEEPEP_UBX_EP16_GROUP4_FAST_DEFER_CLEAR=str(defer))
  for phase,count in [('smoke',4),('full',24)]:
   label='config'+key+'_'+phase;await_idle(label);out=run/(label+'.json')
   owned(label,[py,root/'scripts/npu_group4_ab_verify.py','--phase',phase,'--out',out],variant)
   d=json.loads(out.read_text());assert d['status']=='EXACT_PASS' and d['case_count']==count and d['ranks']==16
   r.setdefault('verification',{})[label]=dict(status=d['status'],cases=count);save()
 for key,(f,defer) in configs.items():
  label='clock_config'+key;await_idle(label);out=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_group4_defer_bench.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31721','--shmem-endpoint','tcp://127.0.0.1:31722'],dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_FINAL56=str(f),DEEPEP_UBX_EP16_GROUP4_FAST_DEFER_CLEAR=str(defer)))
  d=json.loads(out.read_text());assert set(d)=={'v2_bs32','v2_bs64','v2_bs128'}
  r['results'][key]={}
  for case,v in d.items():
   assert (v['final56'],v['defer_clear'])==(f,defer) and v['dispatch_mask']==0 and v['plan_mask']==3 and v['fm_cores']==21 and v['seed']==1 and v['clock_records_verified']==44800 and v['max_abs']==0
   assert (v['tight_probe'],v['output_slots'],v['sameplane'])==(1,6,0)
   r['results'][key][case]=[v[k] for k in r['columns']]
  save()
 r['best_by_bs']={case:min(r['results'],key=lambda m:r['results'][m][case][0]) for case in ('v2_bs32','v2_bs64','v2_bs128')}
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();compact=dict(r);compact.pop('model_errors',None);compact['verification']={k:v['status'] for k,v in r.get('verification',{}).items()};out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
