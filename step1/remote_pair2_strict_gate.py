"""pair2_strict Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('pair2-strict-gate-'+str(time.time_ns()));run.mkdir()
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='pair2_strict',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_PAIR2_STRICT_FM_CORES='16',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r.update(pre=await_idle('pre'),fm_cores=16,model_accuracy_status='UNASSESSED',dispatch={})
 # Independent Dispatch D1 gate comes before Combine validation/performance.
 for label,path in [('control','direct'),('pair2_strict','pair2_strict')]:
  await_idle('dispatch_'+label);out=run/('dispatch_'+label+'.json')
  cmd=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','64','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','1000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50','--correctness-repeats','1','--seed','1','--route','normal','--master-addr','127.0.0.1','--master-port','31011','--shmem-ip-port','tcp://127.0.0.1:31012','--output-dir',run/('dispatch_'+label+'-traces'),'--run-name',label,'--output',out]
  owned('dispatch_'+label,cmd,dict(env,DEEPEP_UBX_EP16_COMBINE_PATH=path),600)
  d=json.loads(out.read_text());values={}
  for row in d.get('results',[]):
   disp=row['dispatch'];means=[x['mean_us'] for x in disp['ranks']];assert len(means)==16 and min(means)>0
   values[str(row['config']['B'])]=round(disp.get('slowest_rank_mean_us',max(means)),2)
  assert set(values)=={'32','64','128'};r['dispatch'][label]=values;save()
 r['dispatch_delta_us']={b:round(r['dispatch']['pair2_strict'][b]-r['dispatch']['control'][b],2) for b in ('32','64','128')};save()
 for phase,count in [('smoke',4),('full',27)]:
  label='correctness_'+phase;await_idle(label);out=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_pair2_strict_verify.py','--phase',phase,'--out',out],env)
  d=json.loads(out.read_text());assert d['status']=='EXACT_PASS' and d['case_count']==count and d['ranks']==16
  r[label]={k:d[k] for k in ('status','case_count','ranks')};save()
 await_idle('combine_clock');out=run/'combine.json'
 owned('combine_clock',[py,root/'scripts/npu_pair2_strict_bench.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/'combine-traces','--out',out,'--master-port','31021','--shmem-endpoint','tcp://127.0.0.1:31022'],env)
 d=json.loads(out.read_text());assert set(d)=={'v2_bs32','v2_bs64','v2_bs128'}
 r['columns']=['slow_mean','med_mean','slow_p99','tail10_slow_mean'];r['combine']={};r['model_error']={}
 for label,v in d.items():
  assert v['fm_cores']==16 and v['seed']==1 and v['clock_records_verified']==44800 and v['max_abs']==0 and v['correctness_reference']=='ordered_bf16_pair2_strict'
  r['combine'][label]=[v[k] for k in r['columns']]
  errors=v['model_error_ranks']
  r['model_error'][label]=dict(max_abs=max(x['max_abs'] for x in errors),max_relative_nonzero=max(x['max_relative_nonzero'] for x in errors),min_cosine=min(x['min_cosine'] for x in errors),max_normalized_l2=None if any(x['max_normalized_l2'] is None for x in errors) else max(x['max_normalized_l2'] for x in errors),zero_golden_nonzero_output=sum(x['zero_golden_nonzero_output'] for x in errors))
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
