"""Plane8 M1 metadata and Dispatch A/B gate; stop at first failed phase."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('plane8-m1-gate-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+1800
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='plane8',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_DIRECT_SEND_WIRES='16',DEEPEP_UBX_EP16_DIRECT_EARLY_CREDIT='0',DEEPEP_UBX_EP16_DIRECT_ENTRY_READ='0',DEEPEP_UBX_EP16_DIRECT_VALIDATE_METADATA='0',DEEPEP_UBX_EP16_DIRECT_REMOTE_FIRST='0',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r['pre']=await_idle('pre');output=run/'metadata.json'
 owned('metadata_oracle',[py,root/'scripts/npu_plane8_m1_verify.py','--out',output],env)
 d=json.loads(output.read_text());assert d['status']=='EXACT_PASS' and d['ranks']==16 and d['case_count']==21
 r['metadata_oracle']={k:d[k] for k in ('status','ranks','case_count')};save()
 r['dispatch']={}
 for label,path in [('control','direct'),('plane8','plane8')]:
  await_idle(label);output=run/(label+'.json')
  cmd=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','64','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','1000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50','--correctness-repeats','1','--seed','1','--route','normal','--master-addr','127.0.0.1','--master-port','30811','--shmem-ip-port','tcp://127.0.0.1:30812','--output-dir',run/(label+'-traces'),'--run-name',label,'--output',output]
  owned(label,cmd,dict(env,DEEPEP_UBX_EP16_COMBINE_PATH=path),600)
  data=json.loads(output.read_text());values={}
  for row in data.get('results',[]):
   b=row['config']['B'];disp=row['dispatch'];ranks=disp['ranks'];means=[x['mean_us'] for x in ranks]
   assert len(means)==16 and all(x>0 for x in means)
   values[str(b)]=round(disp.get('slowest_rank_mean_us',max(means)),2)
  assert set(values)=={'32','64','128'}
  r['dispatch'][label]=values;save()
 r['dispatch_delta_us']={bs:round(r['dispatch']['plane8'][bs]-r['dispatch']['control'][bs],2) for bs in ('32','64','128')}
 r['dispatch_no_regression_observed']=all(v<=0 for v in r['dispatch_delta_us'].values())
 changed=[label for label in r.get('waited_before',{}) if label.startswith('post_')]
 if changed:r['post_occupancy_changed']=changed
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
