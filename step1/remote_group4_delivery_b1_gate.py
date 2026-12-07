"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-delivery-b1-gate-'+str(time.time_ns()));run.mkdir()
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4_fast',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_GROUP4_FAST_FM_CORES='21',DEEPEP_UBX_EP16_GROUP4_FAST_PLAN_MASK='3',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_GROUP4_FAST_TIGHT_PROBE='1',DEEPEP_UBX_EP16_GROUP4_FAST_OUTPUT_SLOTS='6',DEEPEP_UBX_EP16_GROUP4_FAST_SAMEPLANE='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r.update(pre=await_idle('pre'),fm_cores=21,model_accuracy_status='UNASSESSED')
 r['dispatch']={}
 r['columns']=['slow_mean','med_mean','slow_p99','tail10_slow_mean']
 r['masks']={'0':'control','1':'fast_metadata','2':'owner_snapshot_batch','3':'both'}
 # Correctness of changed metadata and output before independent Dispatch timings.
 for mask in ('1','2','3'):
  variant=dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_DISPATCH_MASK=mask)
  for phase,count in [('smoke',4),('full',24)]:
   label='mask'+mask+'_'+phase;await_idle(label);out=run/(label+'.json')
   owned(label,[py,root/'scripts/npu_group4_ab_verify.py','--phase',phase,'--out',out],variant)
   d=json.loads(out.read_text());assert d['status']=='EXACT_PASS' and d['case_count']==count and d['ranks']==16
   r.setdefault('verification',{})[label]=dict(status=d['status'],cases=count);save()
 for label,path,mask in [('direct','direct','0'),('0','group4_fast','0'),('1','group4_fast','1'),('2','group4_fast','2'),('3','group4_fast','3')]:
  await_idle('dispatch_'+label);out=run/('dispatch_'+label+'.json')
  cmd=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','64','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','2000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50','--correctness-repeats','1','--seed','1','--route','normal','--master-addr','127.0.0.1','--master-port','31511','--shmem-ip-port','tcp://127.0.0.1:31512','--output-dir',run/('dispatch_'+label+'-traces'),'--run-name',label,'--output',out]
  owned('dispatch_'+label,cmd,dict(env,DEEPEP_UBX_EP16_COMBINE_PATH=path,DEEPEP_UBX_EP16_GROUP4_FAST_DISPATCH_MASK=mask),600)
  d=json.loads(out.read_text());values={}
  for row in d.get('results',[]):
   disp=row['dispatch'];means=[x['mean_us'] for x in disp['ranks']];assert len(means)==16 and min(means)>0
   values[str(row['config']['B'])]=round(disp.get('slowest_rank_mean_us',max(means)),2)
  assert set(values)=={'32','64','128'};r['dispatch'][label]=values;save()
 r['dispatch_delta_us']={m:{b:round(r['dispatch'][m][b]-r['dispatch']['direct'][b],2) for b in ('32','64','128')} for m in ('0','1','2','3')}
 # Confirm the two relevant Dispatch settings leave A6 Combine performance intact.
 for mask in ('0','3'):
  label='combine_mask'+mask;await_idle(label);out=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_group4_delivery_bench.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31521','--shmem-endpoint','tcp://127.0.0.1:31522'],dict(env,DEEPEP_UBX_EP16_GROUP4_FAST_DISPATCH_MASK=mask))
  d=json.loads(out.read_text());assert set(d)=={'v2_bs32','v2_bs64','v2_bs128'}
  r['results'][mask]={}
  for case,v in d.items():
   assert v['plan_mask']==3 and v['dispatch_mask']==int(mask) and v['fm_cores']==21 and v['seed']==1 and v['clock_records_verified']==44800 and v['max_abs']==0
   assert (v['tight_probe'],v['output_slots'],v['sameplane'])==(1,6,0)
   r['results'][mask][case]=[v[k] for k in r['columns']]
  save()
 r['best_dispatch_by_bs']={b:min(('0','1','2','3'),key=lambda m:r['dispatch'][m][b]) for b in ('32','64','128')}
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();compact=dict(r);compact.pop('model_errors',None);compact['verification']={k:v['status'] for k,v in r.get('verification',{}).items()};out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
