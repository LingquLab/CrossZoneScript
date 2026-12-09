"""Bounded native Clos correctness acceptance; green-local evidence only."""
import datetime,json,os,random,shlex,signal,socket,subprocess,time
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-native-clos-c10a407-host84-build-v1')
root=Path('/root/deepep-build-validation/ep16-native-clos-c10a407-host84-check-bs512-v2')
assert not root.exists(),'Preserve prior acceptance; inspect receipt without replay'
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['revision']=='c10a407b854c5279899d799907f01a4417769f51'
cfg=json.loads((build/'config.json').read_text())
runtime=p['runtimes']['baseline'];assert runtime['revision']==p['revision']
prior_root=Path('/root/deepep-build-validation/ep16-native-clos-c10a407-host84-check-v1')
prior=json.loads((prior_root/'check-receipt.json').read_text())
assert prior['revision']==p['revision']
prior_pid=prior.get('active',{}).get('pid')
assert prior_pid and not (Path('/proc')/str(prior_pid)).exists(),'Prior process still present; do not overlap'
prior_rows=[json.loads(f.read_text()) for f in (prior_root/'bs256').glob('rank-*/bs-*-correctness.json')]
assert len(prior_rows)==16 and {r['rank'] for r in prior_rows}==set(range(16))
assert all(r['correctness']=='PASS' and r['bs']==256 and r['signed_replays']==6 and r['clos_urma_inspection']['active']==6 and r['clos_urma_inspection']['allocated']==11 for r in prior_rows)
root.mkdir();receipt=root/'check-receipt.json'
state=dict(status='ADMITTING',host='90.90.93.84',revision=p['revision'],device_launch=False,completed=0,planned=1,cases=[])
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
 for bs in (512,):
  state.update(phase='bs'+str(bs),status='ADMITTING');save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  output=root/('bs'+str(bs))
  base=random.choice(range(40000,59000,500));master=free_port();bootstrap=free_port()
  values=dict(DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='1',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(bootstrap),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=str(base)+'-'+str(base+199),HCCL_HOST_SOCKET_PORT_RANGE=str(base+200)+'-'+str(base+399),EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(master),p['harness'],'--clos-urma','--check-only','--require-clock-alignment','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--output',str(output)]
  log=root/('bs'+str(bs)+'.log');case=dict(bs=bs,status='RUNNING');state['cases'].append(case)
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
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['world']==16 and r['clos_urma'] and r['signed_replays']==6 for r in rows)
  inspections=[r['clos_urma_inspection'] for r in rows]
  assert all(r['active']==6 and r['allocated']<=11 for r in inspections)
  obs=case.get('process_observation',{})
  assert obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'),'ISOLATION_NOT_ESTABLISHED'
  case.update(status='EXACT_PASS',correctness_ranks=16,signed_replays=6,allocated=sorted({r['allocated'] for r in inspections}),active_jettys=sorted({r['active'] for r in inspections}))
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
