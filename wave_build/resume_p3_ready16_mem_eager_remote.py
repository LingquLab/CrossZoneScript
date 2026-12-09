"""Bounded native Clos correctness acceptance; green-local evidence only."""
import datetime,json,os,random,shlex,signal,socket,subprocess,time,shutil
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
root=Path('/root/deepep-build-validation/ep16-p3-ready16-mem-eager-recovery-8c9e19e-v2')
assert not root.exists(),'Preserve prior screening; inspect saved receipt without replay'
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['revision']=='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
cfg=json.loads((build/'config.json').read_text())
runtime=p['runtimes']['wave'];assert runtime['revision']==p['revision']
replica_build=Path('/root/deepep-build-validation/ep16-p3-ready-replica-sweep-8c9e19e-v1/replicas16-plain-build')
replica=json.loads((replica_build/'prepare-receipt.json').read_text())
assert replica['status']=='PREPARED' and replica['candidate_revision']=='8c9e19e6345f20f710d476ddde4567e9665af3bb' and replica['ready_replicas']==16 and replica['publish_fence']==0 and not replica['diagnostic_only']
prior_root=Path('/root/deepep-build-validation/ep16-p3-ready16-graph-mem-ab-8c9e19e-v1')
prior=json.loads((prior_root/'screen-receipt.json').read_text())
assert prior['status']=='FAIL' and prior['completed']==2 and prior.get('active') is None
accepted=[case for case in prior['cases'] if case.get('probe')=='graph']
assert len(accepted)==2 and {case['bs'] for case in accepted}=={256,512}
assert all(case['status']=='EXACT_PASS' and case['signed_replays']==6 and case['exit_code']==0 for case in accepted)
failed=prior['cases'][-1];assert failed['bs']==256 and failed['variant']=='baseline_mem' and failed['exit_code']==1
root.mkdir();receipt=root/'screen-receipt.json'
entries={}
for probe,overlay in [('graph',GRAPH_HARNESS),('eager',HARNESS)]:
 harness_root=root/('harness-'+probe)
 shutil.copytree(Path(p['harness']).parents[1],harness_root/'tests',ignore=shutil.ignore_patterns('__pycache__'))
 for rel,text in overlay['files'].items():
  target=harness_root/rel;target.write_text(text)
 entries[probe]=str(harness_root/'tests/ubx/test_combine.py')
assert 'NPUGraph' not in Path(entries['eager']).read_text()
assert 'profiler.profile' not in Path(entries['graph']).read_text()
production_runtime=runtime
replica_runtime=replica['runtimes']['wave']
mem_build=Path('/root/deepep-build-validation/ep16-native-clos-c10a407-host84-build-v1')
mem=json.loads((mem_build/'prepare-receipt.json').read_text())
assert mem['status']=='PREPARED' and mem['revision']=='c10a407b854c5279899d799907f01a4417769f51'
mem_runtime=mem['runtimes']['baseline']

state=dict(status='ADMITTING',host='90.90.93.84',revision=replica['candidate_revision'],baseline_revision=p['revision'],device_launch=False,completed=0,planned=4,cases=[],execution_mode="separate_graph_correctness_and_eager_profile",harness_base_revision=p["revision"],settings=dict(topology="4x4",fm="urma",wave_tokens=32,clos_owners=6,warmup=5,iters=20))
def save():receipt.write_text(json.dumps(state,indent=2))
def occupancy():
 inventory=dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3),'Occupancy query failed'
 view=json.loads(q.stdout)['environments'][0]
 return dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d.get('state')!='idle'])
def admit():
 deadline=time.monotonic()+120;clean=0
 while True:
  view=occupancy();state['occupancy']=view;save()
  clean=clean+1 if view['status']=='idle' else 0
  if clean>=2:return True
  if view['status']=='indeterminate' or time.monotonic()>=deadline:return False
  time.sleep(5)
def free_port():
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
save()
try:
 for bs,variant,probe in ((256,"baseline_mem","eager"),(256,"replicas16","eager"),(512,"baseline_mem","eager"),(512,"replicas16","eager")):
  mode="baseline" if variant=="baseline_mem" else "4x4"
  name='bs'+str(bs)+'-'+variant+'-'+probe
  runtime=mem_runtime if variant=='baseline_mem' else replica_runtime
  state.update(phase=name,status='ADMITTING');save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  output=root/name
  base=random.choice(range(40000,59000,500));master=free_port();bootstrap=free_port()
  values=dict(DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='0',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(bootstrap),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=str(base)+'-'+str(base+199),HCCL_HOST_SOCKET_PORT_RANGE=str(base+200)+'-'+str(base+399),EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(master),entries[probe],*(['--check-only'] if probe=='graph' else ['--eager-profile']),'--require-clock-alignment','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--clock-lead-us','2000000','--clock-interval-us','10000','--output',str(output)]
  args+=['--combine-version',mode,'--wave-fm','urma','--wave-tokens','32','--wave-clos-owners','6']
  log=root/(name+'.log');case=dict(bs=bs,mode=mode,variant=variant,probe=probe,kernel_revision=mem['revision'] if variant=='baseline_mem' else replica['candidate_revision'],status='RUNNING');state['cases'].append(case)
  observation={}
  with log.open('wb') as stream:
   process=subprocess.Popen(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],cwd=root,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
   state.update(status='RUNNING',device_launch=True,active=dict(pid=process.pid,bs=bs));save()
   deadline=time.monotonic()+900;next_sample=0
   while process.poll() is None and time.monotonic()<deadline:
    if time.monotonic()>=next_sample:
     record_observation(root,observation,process.pid);case['process_observation']=observation.get('process_observation',{});save();next_sample=time.monotonic()+5
    time.sleep(2)
   if process.poll() is None:
    os.killpg(process.pid,signal.SIGTERM)
    try:process.wait(timeout=20)
    except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10)
    case['timeout']=True
  state['active']=None;case['exit_code']=process.returncode
  if process.returncode:
   lines=log.read_text(errors='replace').splitlines()
   errors=[s[:350] for s in lines if any(word in s for word in ('RuntimeError:','AssertionError:','ValueError:','ImportError:','error:','Error:'))]
   case.update(status='FAIL',first_errors=errors[:4] or [s[:250] for s in lines[-3:]])
   state['status']='FAIL';save();break
  files=list(output.glob('rank-*/bs-*-correctness.json'));assert len(files)==16,'Missing correctness ranks'
  rows=[json.loads(path.read_text()) for path in files]
  assert {r['rank'] for r in rows}==set(range(16))
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['world']==16 and r['combine_version']==mode and (mode=='baseline' or (r['wave_fm']=='urma' and r['wave_tokens']==32 and r['wave_clos_owners']==6)) for r in rows)
  obs=case.get('process_observation',{})
  assert obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'),'ISOLATION_NOT_ESTABLISHED'
  if probe=='graph':
   assert all(row['signed_replays']==6 for row in rows)
   assert not list(output.glob('bs-*-rank-mean.json'))
   case.update(status='EXACT_PASS',correctness_ranks=16,signed_replays=6,graph=True,profiler=False)
  else:
   reports=list(output.glob('bs-*-rank-mean.json'));assert len(reports)==1
   report=json.loads(reports[0].read_text())
   assert report['clock_quality']=='aligned' and report['execution_mode']=='eager' and report['samples']==20 and report['bs']==bs and report['world']==16 and report['combine_version']==mode and (mode=='baseline' or (report['wave_fm']=='urma' and report['wave_tokens']==32 and report['wave_clos_owners']==6))
   case.update(status='PASS',correctness_ranks=16,mean_us=report['slow_mean_us'],med_us=report['med_mean_us'],p99_us=report['slow_p99_us'],clock_quality=report['clock_quality'],graph=False,profiler=True)
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
