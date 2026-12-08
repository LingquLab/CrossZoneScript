"""Fresh URMA/MTE pilot; wait for idle cards without signaling occupants."""
import json,os,re,socket,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.188'
run=root/('rank0-token-size-full-'+str(time.time_ns()));run.mkdir()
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='mte',DEEPEP_SHMEM_DENSE_QPS='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env.update(HCCL_NPU_SOCKET_PORT_RANGE='53000-53199',HCCL_HOST_SOCKET_PORT_RANGE='53200-53399')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[key]=str(root/'jit-cache')
 py=root/'runtime/bin/python';bench=root/'source/tests/elastic/run_ep16_urma_topology_bench.py'
 import hashlib
 topology=Path('/etc/hccl_rootinfo.json')
 if not topology.is_file():topology=Path('/var/run/ascend-topologyd/virtualTopology.xml')
 assert topology.is_file() and topology.stat().st_size>0
 r['topology_sha256']=hashlib.sha256(topology.read_bytes()).hexdigest()
 assert hashlib.sha256((Path(cfg['sdk'])/'lib/libshmem.so').read_bytes()).hexdigest()=='2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'
 old=root/'rank0-token-size-lastcase-1796699474887440125'
 previous=json.loads((old/'receipt.json').read_text());assert previous['status']=='PASS' and previous['completed_cases']==8
 build=json.loads((root/'build-result.json').read_text());assert build['status']=='BUILD_AND_CPU_IMPORT_PASS' and build['wheel_sha256']=='53eee19b95b569d98bc6621bf00e14e82bae59b3ba43fd7cc57c1ec1089a51fb'
 assert cfg['revision']=='2130f9039c1fb837110c0ff2d116e79e4c0c91ca'
 ancestors={os.getpid()};parent=os.getppid()
 while parent>1 and parent not in ancestors:
  ancestors.add(parent)
  try:parent=int(next(line.split()[1] for line in (Path('/proc')/str(parent)/'status').read_text().splitlines() if line.startswith('PPid:')))
  except (FileNotFoundError,StopIteration):break
 for proc in Path('/proc').iterdir():
  if not proc.name.isdigit() or int(proc.name) in ancestors:continue
  try:command=(proc/'cmdline').read_bytes()
  except (FileNotFoundError,ProcessLookupError):continue
  assert str(root).encode() not in command,'Prior candidate process remains; no new launch'
 r.update(build_reexecuted=False,wheel_sha256=build['wheel_sha256'],pre=await_idle('pre'),
          scope='rank0_three_remote_groups_bytes_per_token',qps=1,warmup=10,iters=50,
          tokens_per_target=[8,16,32,64,128,256,512],token_sizes=[4096,8192,16384],
          columns=['end_to_end_mean_us','aggregate_GBps'],latency_bandwidth={},completed_cases=0,
          completed_batches=[],max_pair_bound_ns=0,max_start_skew_ns=0)
 sources=[]
 for token_bytes in r['token_sizes']:
  r['latency_bandwidth'][str(token_bytes)]={}
  for lanes in (1,2,3,4):
   batch_index=len(r['completed_batches']);mode='fanout_'+str(lanes)
   label='token'+str(token_bytes)+'_'+mode;out=run/(label+'.json');await_idle(label)
   env['HCCL_NPU_SOCKET_PORT_RANGE']=str(53000+batch_index*100)+'-'+str(53099+batch_index*100)
   env['HCCL_HOST_SOCKET_PORT_RANGE']=str(55000+batch_index*100)+'-'+str(55099+batch_index*100)
   with socket.socket() as endpoint_probe:
    endpoint_probe.bind(('127.0.0.1',0));endpoint='tcp://127.0.0.1:'+str(endpoint_probe.getsockname()[1])
   args=[py,'-m','torch.distributed.run','--standalone','--nproc-per-node=16',bench,
         '--modes',mode,'--bs','8,16,32,64,128,256,512','--transports','urma,mte','--qps','1',
         '--warmup','10','--iters','50','--clock-align','--clock-align-lead-us','1000000',
         '--clock-align-interval-us','20000','--token-bytes',str(token_bytes),'--workspace-mib','256',
         '--endpoint',endpoint,'--output',out]
   owned(label,args,env,1200)
   d=json.loads(out.read_text());assert d['status']=='PASS' and len(d['results'])==14
   assert d['alignment_protocol']=='repository-clock-model-graph-wait'
   assert len({(x['bs'],x['transport']) for x in d['results']})==14
   values={}
   for row in d['results']:
    assert row['status']=='PASS' and row['token_bytes']==token_bytes and row['payload_semantics']=='one_packet_per_token'
    assert row['mode']==mode and row['qps_per_peer']==1 and row['sender_rank']==0
    assert row['peer_payload_bytes']==row['bs']*token_bytes and row['num_chunks']==row['bs']
    assert len(row['receiver_ranks'])==3*lanes and row['sender_metrics']['total_tx_bytes']==row['bs']*token_bytes*3*lanes
    assert len(row['ownership_ranks'])==16 and all(v['passed'] for v in row['ownership_ranks'])
    for phase in ('first_validation_ranks','final_validation_ranks'):
     assert len(row[phase])==16 and all(v['mismatched_bytes']==0 and v['guard_mismatches']==0 for v in row[phase])
    align=row['clock_alignment_ranks'];assert len(align)==16
    for a in align:
     assert not any(a['errors']) and len(a['wait_records'])==50
     assert a['evidence']['pair_error_bound_ns_max']<=5000 and a['evidence']['actual_core0_start_skew_ns_max']<=10000
    r['max_pair_bound_ns']=max(r['max_pair_bound_ns'],max(a['evidence']['pair_error_bound_ns_max'] for a in align))
    r['max_start_skew_ns']=max(r['max_start_skew_ns'],max(a['evidence']['actual_core0_start_skew_ns_max'] for a in align))
    m=row['end_to_end_metrics'];values.setdefault(row['transport'],[]).append([m['slowest_mean_us'],m['effective_total_gbps']])
   assert len(values)==2 and all(len(v)==7 for v in values.values())
   r['latency_bandwidth'][str(token_bytes)][mode]=values
   r['completed_cases']+=14;r['completed_batches'].append(label);sources.append(str(out))
   (run/'result-index.json').write_text(json.dumps(dict(status='RUNNING',revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],cases=r['completed_cases'],sources=sources),indent=2));save()
 assert r['completed_cases']==168
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
 (run/'result-index.json').write_text(json.dumps(dict(status='PASS',revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],cases=168,sources=sources),indent=2))
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save()
fields=('status','phase','run','revision','host','cann','pre','post','scope','qps','warmup','iters','tokens_per_target','token_sizes','columns','latency_bandwidth','max_pair_bound_ns','max_start_skew_ns','completed_cases','error','waiting_before','owned_pgid','first_errors','build_reexecuted','wheel_sha256')
compact={k:r[k] for k in fields if k in r}
out=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<6500;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
