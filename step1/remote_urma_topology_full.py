"""Fresh URMA/MTE pilot; wait for idle cards without signaling occupants."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('urma-topology-full-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+4800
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='mte',DEEPEP_SHMEM_DENSE_QPS='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[key]=str(root/'jit-cache')
 py=root/'runtime/bin/python';bench=root/'source/tests/elastic/run_ep16_urma_topology_bench.py'
 import hashlib
 topology=Path('/etc/hccl_rootinfo.json')
 assert topology.is_file() and hashlib.sha256(topology.read_bytes()).hexdigest()=='9a10a1f5cf5fbcf300b7b09824dff6e832f8b8443e3422802ab071c718176fe1','Validated topology missing or changed; no launch'
 r['topology_sha256']='9a10a1f5cf5fbcf300b7b09824dff6e832f8b8443e3422802ab071c718176fe1'
 previous=root/'urma-topology-pilot-1796652959083418302'/'receipt.json'
 prior=json.loads(previous.read_text());assert prior['status']=='PASS' and prior['revision']==cfg['revision'] and prior['completed_cases']==24
 build=json.loads((root/'build-result.json').read_text());assert build['wheel_sha256']=='7763376dc4edbc6a6709c193a4577ba394e67eda40d07132ed2a243ef70d7f2b'
 r['timing_limit']='host_barrier_launch_skew_not_device_aligned'
 r.update(pre=await_idle('pre'),scope='traffic_dependency_model_not_numeric_combine',qps=1,warmup=10,iters=50,batches=[32,64,128,256,512],transports=['urma','mte'])
 label='full';out=run/'full.json';await_idle(label)
 args=[py,'-m','torch.distributed.run','--standalone','--nproc-per-node=16',bench,'--suite','all','--bs','32,64,128,256,512','--transports','urma,mte','--qps','1','--chunk-tokens','32','--warmup','10','--iters','50','--workspace-mib','256','--endpoint','tcp://127.0.0.1:32002','--output',out]
 owned(label,args,env,4500)
 d=json.loads(out.read_text());assert d['status']=='PASS' and d['world']==16 and d['warmup']==10 and d['iters']==50
 assert len(d['results'])==120 and d['timing_scope']==r['scope']
 assert d['cycle_frequency_source']=='native.low_latency_clock_cycles_per_second'
 r['means_us']={}
 for row in d['results']:
  assert row['status']=='PASS' and row['bs'] in [32,64,128,256,512] and row['qps_per_peer']==1
  assert len(row['ownership_ranks'])==16 and all(v['passed'] for v in row['ownership_ranks'])
  for phase in ('first_validation_ranks','final_validation_ranks'):
   assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
  r['means_us'].setdefault(row['mode'],{}).setdefault(row['transport'],[]).append(row['cycle_metrics']['slowest_mean_us'])
 assert len(r['means_us'])==12 and all(len(v)==2 and all(len(values)==5 for values in v.values()) for v in r['means_us'].values())
 r['completed_cases']=120;r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save()
fields=('status','phase','run','revision','host','cann','pre','post','scope','qps','warmup','iters','batches','transports','means_us','timing_limit','completed_cases','error','waiting_before','owned_pgid','first_errors')
compact={k:r[k] for k in fields if k in r}
out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<2800;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
