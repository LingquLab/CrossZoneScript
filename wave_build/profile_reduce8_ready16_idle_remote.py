"""Separate Graph acceptance and matched eager timeline profiling for w16/w32."""
import contextlib,io,json,os,random,shlex,shutil,signal,socket,subprocess,time,statistics
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1')
p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']==MANIFEST['revision']
cfg=json.loads((build/'config.json').read_text());plain_runtime=p['runtimes']['wave']
prior_root=build/'wave-timeline-v1'
prior=json.loads((prior_root/'receipt.json').read_text())
assert prior.get('active') is None
assert prior.get('error')=='ISOLATION_NOT_ESTABLISHED'
profile_build=prior_root/'profile-build'
profile=json.loads((profile_build/'prepare-receipt.json').read_text())
assert profile['status']=='PREPARED' and profile['profile_record_bytes']==3200
profile_runtime=profile['runtimes']['wave']
tests=prior_root/'harness/tests';eager=tests/'ubx/test_combine.py';graph=tests/'ubx/test_combine_graph.py'
assert 'NPUGraph' not in eager.read_text() and 'profiler.profile' not in graph.read_text()
failed=json.loads((build/'reduce8-ready16-timeline-v1/receipt.json').read_text())
assert failed['status']=='FAIL' and failed['completed']==1 and failed.get('active') is None
assert failed['cases'][0]['status']=='PASS' and failed['cases'][1]['probe']=='trace'
admission=json.loads((build/'reduce8-ready16-timeline-retry-v1/receipt.json').read_text())
assert admission['status']=='WAITING_FOR_IDLE' and admission['completed']==0 and not admission['cases'] and admission.get('active') is None
root=build/'reduce8-ready16-timeline-idle-v1';assert not root.exists(),'Inspect saved recovery state without replay';root.mkdir()
state=dict(status='PREPARING',revision=p['revision'],host='90.90.93.84',completed=0,planned=1,cases=[],active=None,prior_w32_graph_acceptance=True)
def save():(root/'receipt.json').write_text(json.dumps(state,indent=2))
save()
def occupancy():
 inventory=dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3)
 view=json.loads(q.stdout)['environments'][0]
 return dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d.get('state')!='idle'])
def admit():
 deadline=time.monotonic()+120;clean=0
 while True:
  view=occupancy();state['occupancy']=view;save();clean=clean+1 if view['status']=='idle' else 0
  if clean==7:return True
  if view['status']=='indeterminate' or time.monotonic()>=deadline:return False
  time.sleep(5)
def port():
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
def trace_summary(output,wave):
 profiles=[json.loads(f.read_text()) for f in output.glob('rank-*/bs-256-wave-p3-gate0-profile.json')];assert len(profiles)==16
 groups={}
 for evidence in profiles:
  assert evidence['schema']==6 and evidence['wave_tokens']==wave and len(evidence['records'])==112
  for row in evidence['records']:groups.setdefault((row[1],row[0]),[]).append(row)
 waves=[[] for _ in range(256//wave)];tails=[];controls=[]
 for rows in groups.values():
  assert len(rows)==56
  origin=min(r[4] for r in rows);coord=next(r for r in rows if r[2]==9);c0=next(r for r in rows if r[2]==0)
  reducers=[r for r in rows if r[2]>9];senders=[r for r in rows if r[2]<9]
  def stamp(values):
   valid=[v for v in values if v];return (max(valid)-origin)/1000 if valid else None
  controls.append([coord[8]/1000,coord[9]/1000,coord[10]/1000,coord[11]])
  tails.append([stamp(r[12] for r in reducers),stamp(r[15] for r in reducers),(c0[14]-origin)/1000,stamp(r[5] for r in rows)])
  for w in range(256//wave):
   off=16+w*24
   waves[w].append([stamp(r[off+1] for r in senders if r[2]<3),stamp(r[off+1] for r in senders if r[2]>=3),stamp([coord[off+7]]),stamp(r[off+16] for r in reducers if r[off+18]),stamp(r[off+4] for r in reducers if r[off+18]),stamp(r[off+5] for r in reducers),stamp([coord[off+8]]),stamp(r[off+17] for r in reducers if r[off+19]),stamp(r[off+6] for r in reducers if r[off+19])])
 def med(matrix):
  return [round(statistics.median(v),3) if (v:=[r[i] for r in matrix if r[i] is not None]) else None for i in range(len(matrix[0]))]
 return dict(columns=['fm_send0_return_last','clos_send0_return_last','s0_observed','partial_begin_last','partial_issue_end_last','partial_marker_done_upper_last','s1_observed','final_begin_last','final_issue_end_last'],waves=[med(m) for m in waves],coordinator_columns=['scan_s0','scan_s1','partial_join','partial_join_calls'],coordinator=med(controls),tail_columns=['output_drain','consumer_done','credit_join','kernel_end'],tail=med(tails))

try:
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
 state['hccl_command_local_path']=True;save()
 specs=((256,32,'trace'),)
 for bs,wave,probe in specs:
  name=f'bs{bs}-w{wave}-{probe}';state.update(status='ADMITTING',phase=name);save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  runtime=profile_runtime if probe=='trace' else plain_runtime;entry=graph if probe=='graph' else eager;output=root/name
  base=random.choice(range(40000,59000,500))
  values=dict(DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='0',DEEPEP_WAVE_DIAGNOSTIC='1' if probe=='trace' else '0',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(port()),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=f'{base}-{base+199}',HCCL_HOST_SOCKET_PORT_RANGE=f'{base+200}-{base+399}',EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  prefix+=library_prefix
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(port()),str(entry),'--check-only' if probe=='graph' else '--eager-profile','--require-clock-alignment','--combine-version','reduce8','--wave-fm','mem','--wave-tokens',str(wave),'--wave-clos-owners','6','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--clock-lead-us','2000000','--clock-interval-us','10000','--output',str(output)]
  case=dict(bs=bs,wave_tokens=wave,probe=probe,status='RUNNING');state['cases'].append(case);observation={};log=root/(name+'.log')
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
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['combine_version']=='reduce8' and r['wave_tokens']==wave for r in records)
  obs=case['process_observation'];assert obs['samples'] and not obs['unclassified_devices'] and not obs['unrecognized_devices'],'ISOLATION_NOT_ESTABLISHED'
  if probe=='graph':assert all(r['signed_replays']==6 for r in records);case.update(status='EXACT_PASS',signed_replays=6,graph=True,profiler=False)
  else:
   files=list(output.glob('bs-*-rank-mean.json'));assert len(files)==1;report=json.loads(files[0].read_text());assert report['clock_quality']=='aligned' and report['execution_mode']=='eager' and report['samples']==20
   case.update(status='PASS',mean_us=report['slow_mean_us'],med_us=report['med_mean_us'],p99_us=report['slow_p99_us'],clock_quality='aligned',graph=False,profiler=True)
   if probe=='trace':
    detail=trace_summary(output,wave);(root/(name+'-summary.json')).write_text(json.dumps(detail,indent=2));state.update(trace_columns=detail['columns'],coordinator_columns=detail['coordinator_columns'],tail_columns=detail['tail_columns']);case.update(trace_first_last=[detail['waves'][0],detail['waves'][-1]],coordinator=detail['coordinator'],tail=detail['tail'])
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save()
for case in state['cases']:
 obs=case.pop('process_observation',{});case['observation_samples']=obs.get('samples',0);case['isolation_pass']=bool(obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'))
text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text);raise SystemExit(0 if state['status']=='PASS' else 1)
