"""group4_fast Dispatch and Combine independently; no occupancy signals."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('urma-topology-pilot-configured-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+3000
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
 old=root/'urma-topology-pilot-resume-1796651437929467798'
 previous=json.loads((old/'receipt.json').read_text());assert previous['status']=='FAIL' and previous['phase']=='pilot'
 prior_case=json.loads((old/'pilot.json').read_text());assert prior_case['status']=='FAILED' and not prior_case.get('results') and prior_case.get('failed_case') is None
 ancestors={os.getpid()};parent=os.getppid()
 while parent>1 and parent not in ancestors:
  ancestors.add(parent)
  try:parent=int(next(line.split()[1] for line in (Path('/proc')/str(parent)/'status').read_text().splitlines() if line.startswith('PPid:')))
  except (FileNotFoundError,StopIteration):break
 for proc in Path('/proc').iterdir():
  if not proc.name.isdigit() or int(proc.name) in ancestors:continue
  try:command=(proc/'cmdline').read_bytes()
  except (FileNotFoundError,ProcessLookupError):continue
  assert str(root).encode() not in command,'Prior pilot process remains; no new launch'
 import hashlib
 topology=Path('/etc/hccl_rootinfo.json')
 assert topology.is_file() and hashlib.sha256(topology.read_bytes()).hexdigest()=='9a10a1f5cf5fbcf300b7b09824dff6e832f8b8443e3422802ab071c718176fe1','Validated topology file missing or changed'
 r['topology_sha256']='9a10a1f5cf5fbcf300b7b09824dff6e832f8b8443e3422802ab071c718176fe1'
 build=json.loads((root/'build-result.json').read_text());assert build['status']=='BUILD_AND_CPU_IMPORT_PASS' and build['wheel_sha256']=='4b60389608d0ad58692e9849fa58cada3c0b4353f97191ad91eb96cd89d6e3ba'
 r.update(build_reexecuted=False,wheel_sha256=build['wheel_sha256'],previous_run=old.name,endpoint='tcp://127.0.0.1:32002')
 r.update(pre=await_idle('pre'),scope='traffic_dependency_model_not_numeric_combine',qps=1,warmup=1,iters=3,batch=32,transports=['urma','mte'])
 label='pilot';out=run/'pilot.json';await_idle(label)
 args=[py,'-m','torch.distributed.run','--standalone','--nproc-per-node=16',bench,'--suite','all','--bs','32','--transports','urma,mte','--qps','1','--chunk-tokens','32','--warmup','1','--iters','3','--workspace-mib','256','--endpoint','tcp://127.0.0.1:32002','--output',out]
 owned(label,args,env,2400)
 d=json.loads(out.read_text());assert d['status']=='PASS' and d['world']==16 and d['warmup']==1 and d['iters']==3
 assert len(d['results'])==24 and d['timing_scope']==r['scope']
 assert d['cycle_frequency_source']=='native.low_latency_clock_cycles_per_second'
 r['pilot_rows']=[]
 for row in d['results']:
  assert row['status']=='PASS' and row['bs']==32 and row['qps_per_peer']==1
  assert len(row['ownership_ranks'])==16 and all(v['passed'] for v in row['ownership_ranks'])
  for phase in ('first_validation_ranks','final_validation_ranks'):
   assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
  v=row['cycle_metrics'];r['pilot_rows'].append([row['mode'],row['transport'],v['slowest_mean_us'],v['slowest_p99_us'],v['effective_total_gbps']])
 r['pilot_columns']=['mode','transport','slow_mean_us','slow_p99_us','tx_GBps']
 r['completed_cases']=24;r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save()
fields=('status','phase','run','revision','host','cann','pre','post','scope','qps','warmup','iters','batch','transports','pilot_rows','pilot_columns','completed_cases','error','waiting_before','owned_pgid','first_errors','build_reexecuted','wheel_sha256','previous_run','endpoint','topology_sha256')
compact={k:r[k] for k in fields if k in r}
out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<2800;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
