"""Separate Graph acceptance and matched eager timeline profiling for w16/w32."""
import contextlib,io,json,os,random,shlex,shutil,signal,socket,subprocess,time,statistics
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1')
p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']==MANIFEST['revision']
cfg=json.loads((build/'config.json').read_text());plain_runtime=p['runtimes']['wave']
root=build/'scan-span-bs512-quiet-v1';assert not root.exists(),'Inspect saved state without replay';root.mkdir()
state=dict(status='PREPARING',revision=p['revision'],host='90.90.93.84',completed=0,planned=2,cases=[],active=None)
def save():(root/'receipt.json').write_text(json.dumps(state,indent=2))
save()
runtimes={'baseline':plain_runtime}
try:
 prior=json.loads((build/'scan-span-bs512-remainder-v1/receipt.json').read_text())
 assert prior['completed']==0 and prior['active'] is None and prior['status']=='FAIL'
 assert prior.get('error')=='ISOLATION_NOT_ESTABLISHED'
 previous_root=build/'scan-span-bs512-remainder-v1'
 observations=[json.loads(line) for line in (previous_root/'private-process-observations.jsonl').read_text().splitlines()]
 affected=[]
 for index,row in enumerate(observations):
  if not row['unclassified_devices'] and not row['unrecognized_devices']:continue
  known=set(row.get('known_owner_ids',[]));unknown={pid for device in row['unclassified_devices'] for pid in row['device_processes'].get(str(device),[]) if pid not in known}
  counts=dict(visible_unlinked=0,not_visible_at_sample=0,linked_saved_identity=0)
  for pid in unknown:
   evidence=row.get('unclassified_identity_evidence',{}).get(str(pid),{})
   if evidence.get('state')=='not_visible_at_sample':counts['not_visible_at_sample']+=1
   elif any(int(evidence.get(key,'-1')) in known for key in ('PPid','Tgid')):counts['linked_saved_identity']+=1
   else:counts['visible_unlinked']+=1
  affected.append(dict(sample=index,devices=row['unclassified_devices'],unrecognized=row['unrecognized_devices'],counts=counts))
 state['prior_isolation_evidence']=affected[:6]
 correct=[json.loads(f.read_text()) for f in (previous_root/'bs512-cores-plain').glob('rank-*/bs-*-correctness.json')]
 state['prior_correctness_ranks']=sum(record.get('correctness')=='PASS' for record in correct)
 state['prior_performance_accepted']=False;save()
 # Prefer libraries within the pinned CANN tree; do not install or change global configuration.
 candidates=[]
 search_roots=[Path(cfg['cann']).resolve(),Path(cfg['cann']).resolve().parent,Path('/usr/local/Ascend/hccl')]
 for search_root in search_roots:
  if not search_root.is_dir():continue
  found=set();start=time.monotonic()
  for directory,subdirs,files in os.walk(search_root):
   if time.monotonic()-start>20:raise RuntimeError('HCCL library discovery exceeded time budget')
   if 'libhccl.so' in files:
    library=(Path(directory)/'libhccl.so').resolve()
    if library.is_file():found.add(library)
  if found:
   assert len(found)==1,'Multiple HCCL versions found; inspect installed environment before selecting'
   candidates=list(found);break
 assert len(candidates)==1,'Installed libhccl.so was not found in the CANN search roots'
 library_dirs=[candidates[0].parent,Path(cfg['cann'])/'lib64',Path(cfg['sdk'])/'lib']
 library_prefix='export LD_LIBRARY_PATH='+shlex.quote(':'.join(str(path) for path in library_dirs if path.is_dir()))+':"${LD_LIBRARY_PATH:-}"\n'
 patched_prepare=PREPARE.replace(' for key,value in dict(', ' prefix+=LIBRARY_PREFIX\n for key,value in dict(',1)
 assert patched_prepare!=PREPARE
 state['hccl_command_local_path']=True;save()
 for mode in ('cores','both'):
  profile_build=build/'scan-span-ab-v2'/(mode+'-build')
  receipt=json.loads((profile_build/'prepare-receipt.json').read_text());assert receipt['status']=='PREPARED'
  runtimes[mode]=receipt['runtimes']['wave']
 tests=Path(p['harness']).parents[1];eager=tests/'ubx/test_combine.py';graph=tests/'ubx/test_combine_graph.py'
 assert 'NPUGraph' not in eager.read_text() and 'profiler.profile' not in graph.read_text()
except Exception as exc:
 state.update(status='PREPARE_FAIL',error_type=type(exc).__name__,error=str(exc)[:250]);save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
def occupancy():
 inventory=dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3)
 view=json.loads(q.stdout)['environments'][0]
 return dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d.get('state')!='idle'])
def admit():
 deadline=time.monotonic()+180;clean=0
 while True:
  view=occupancy();state['occupancy']=view;save();clean=clean+1 if view['status']=='idle' else 0
  if clean==7:state['quiet_admission_samples']=clean;save();return True
  if view['status']=='indeterminate' or time.monotonic()>=deadline:return False
  time.sleep(5)
def port():
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
try:
 specs=[(512,mode,'plain') for mode in ('cores','both')]
 for bs,mode,probe in specs:
  wave=32
  name=f'bs{bs}-{mode}-{probe}';state.update(status='ADMITTING',phase=name);save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  runtime=runtimes[mode];entry=graph if probe=='graph' else eager;output=root/name
  base=random.choice(range(40000,59000,500))
  values=dict(DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='0',DEEPEP_WAVE_DIAGNOSTIC='1' if probe=='trace' else '0',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(port()),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=f'{base}-{base+199}',HCCL_HOST_SOCKET_PORT_RANGE=f'{base+200}-{base+399}',EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  prefix+=library_prefix
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(port()),str(entry),'--check-only' if probe=='graph' else '--eager-profile','--require-clock-alignment','--combine-version','4x4','--wave-fm','urma','--wave-tokens',str(wave),'--wave-clos-owners','6','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--clock-lead-us','2000000','--clock-interval-us','10000','--output',str(output)]
  case=dict(bs=bs,variant=mode,wave_tokens=wave,probe=probe,status='RUNNING');state['cases'].append(case);observation={};log=root/(name+'.log')
  with log.open('wb') as stream:
   process=subprocess.Popen(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],cwd=root,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
   state.update(status='RUNNING',active=dict(pid=process.pid,case=name));save();deadline=time.monotonic()+900;next_sample=0
   while process.poll() is None and time.monotonic()<deadline:
    if time.monotonic()>=next_sample:record_observation(root,observation,process.pid);case['process_observation']=observation.get('process_observation',{});save();next_sample=time.monotonic()+5
    time.sleep(2)
   if process.poll() is None:
    os.killpg(process.pid,signal.SIGTERM)
    try:process.wait(timeout=20)
    except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=10)
    case['timeout']=True
  state['active']=None;case['exit_code']=process.returncode
  if process.returncode:
   lines=log.read_text(errors='replace').splitlines();errors=[s[:300] for s in lines if any(k in s for k in ('RuntimeError:','AssertionError:','ValueError:','ImportError:','Error:'))];case.update(status='FAIL',first_errors=errors[:3]);state['status']='FAIL';save();break
  records=[json.loads(f.read_text()) for f in output.glob('rank-*/bs-*-correctness.json')];assert len(records)==16 and {r['rank'] for r in records}==set(range(16))
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['combine_version']=='4x4' and r['wave_tokens']==wave for r in records)
  obs=case['process_observation'];assert obs['samples'] and not obs['unclassified_devices'] and not obs['unrecognized_devices'],'ISOLATION_NOT_ESTABLISHED'
  if probe=='graph':assert all(r['signed_replays']==6 for r in records);case.update(status='EXACT_PASS',signed_replays=6,graph=True,profiler=False)
  else:
   files=list(output.glob('bs-*-rank-mean.json'));assert len(files)==1;report=json.loads(files[0].read_text());assert report['clock_quality']=='aligned' and report['execution_mode']=='eager' and report['samples']==20
   case.update(status='PASS',mean_us=report['slow_mean_us'],med_us=report['med_mean_us'],p99_us=report['slow_p99_us'],clock_quality='aligned',graph=False,profiler=True)
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save()
for case in state['cases']:
 obs=case.pop('process_observation',{});case['observation_samples']=obs.get('samples',0);case['isolation_pass']=bool(obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'))
text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
