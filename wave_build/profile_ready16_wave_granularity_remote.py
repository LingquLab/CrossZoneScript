"""Separate Graph acceptance and matched eager timeline profiling for w16/w32."""
import contextlib,io,json,os,random,shlex,shutil,signal,socket,subprocess,time,statistics
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1')
p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']==MANIFEST['revision']
cfg=json.loads((build/'config.json').read_text());plain_runtime=p['runtimes']['wave']
root=build/'wave-timeline-v1';assert not root.exists(),'Preserve previous diagnostics; inspect receipt without replay';root.mkdir()
state=dict(status='PREPARING',revision=p['revision'],host='90.90.93.84',completed=0,planned=7,cases=[],active=None)
def save():(root/'receipt.json').write_text(json.dumps(state,indent=2))
save()
try:
 profile_build=root/'profile-build'
 exec(PREPARE,dict(BUILD=str(build),ROOT=str(profile_build),REV=p['revision'],MANIFEST=MANIFEST,INSTRUMENT=INSTRUMENT,READER=READER))
 profile=json.loads((profile_build/'prepare-receipt.json').read_text());assert profile['status']=='PREPARED' and profile['profile_record_bytes']==3200
 profile_runtime=profile['runtimes']['wave']
 tests=root/'harness/tests';shutil.copytree(Path(p['harness']).parents[1],tests,ignore=shutil.ignore_patterns('__pycache__'))
 eager=tests/'ubx/test_combine.py';text=eager.read_text()
 needle='            if wave is not None:\n                actual = wave.output.detach().cpu().float().reshape(-1)'
 assert text.count(needle)==1
 text=text.replace(needle,"            if wave is not None:\n                if os.environ.get('DEEPEP_WAVE_DIAGNOSTIC')=='1':\n                    from wave_p3_gate0_reader import save_profile\n                    save_profile(torch,wave,args,rank)\n                actual = wave.output.detach().cpu().float().reshape(-1)")
 compile(text,str(eager),'exec');assert 'NPUGraph' not in text;eager.write_text(text)
 graph=tests/'ubx/test_combine_graph.py';assert 'profiler.profile' not in graph.read_text()
 (tests/'ubx/wave_p3_gate0_reader.py').write_text(READER);(tests/'ubx/instrument_wave_p3_gate0.py').write_text(INSTRUMENT)
except Exception as exc:
 state.update(status='PREPARE_FAIL',error_type=type(exc).__name__,error=str(exc)[:250]);save();print(json.dumps(state,separators=(',',':')));raise SystemExit(1)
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
  if clean==2:return True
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
 count=256//wave;waves=[[] for _ in range(count)];tails=[];controls=[]
 for rows in groups.values():
  assert len(rows)==56
  origin=min(row[4] for row in rows);coord=next(row for row in rows if row[2]==9);c0=next(row for row in rows if row[2]==0)
  reducers=[row for row in rows if row[2]>9];fm=[row for row in rows if row[2]<3];clos=[row for row in rows if 3<=row[2]<9]
  controls.append([coord[8]/1000,coord[9]/1000,coord[10]/1000,coord[11]])
  tails.append([(max(row[12] for row in reducers)-origin)/1000,(max(row[15] for row in reducers)-origin)/1000,(c0[14]-origin)/1000,(max(row[5] for row in rows)-origin)/1000])
  for w in range(count):
   off=16+w*24;active=[r for r in reducers if r[off+18]>0];finals=[r for r in reducers if r[off+19]>0];assert active and finals
   assert all(r[off+16]<=r[off+4] and r[off+17]<=r[off+6] for r in reducers)
   waves[w].append([(max(r[off+1] for r in fm)-origin)/1000,(coord[off+7]-origin)/1000,(min(r[off+16] for r in active)-origin)/1000,(max(r[off+16] for r in active)-origin)/1000,max(r[off+4]-r[off+16] for r in active)/1000,(max(r[off+5] for r in reducers)-origin)/1000,(coord[off+9]-origin)/1000,(min(r[off+2] for r in clos if r[off+2])-origin)/1000,(max(r[off+3] for r in clos)-origin)/1000,(coord[off+8]-origin)/1000,(max(r[off+6] for r in finals)-origin)/1000])
 def med(matrix):return [round(statistics.median(row[i] for row in matrix),3) for i in range(len(matrix[0]))]
 return dict(columns=['fm_return','s0_observed','partial_begin_first','partial_begin_last','max_partial_issue','partial_marker_last','partial_join_observed','clos_begin','clos_return','s1_observed','final_issue_last'],waves=[med(matrix) for matrix in waves],coordinator_columns=['scan_s0','scan_s1','partial_join','partial_join_calls'],coordinator=med(controls),tail_columns=['output_drain','consumer_done','credit_join','kernel_end'],tail=med(tails))
try:
 specs=((256,32,'graph'),(512,32,'graph'),(256,16,'graph'),(256,32,'plain'),(256,32,'trace'),(256,16,'plain'),(256,16,'trace'))
 for bs,wave,probe in specs:
  name=f'bs{bs}-w{wave}-{probe}';state.update(status='ADMITTING',phase=name);save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  runtime=profile_runtime if probe=='trace' else plain_runtime;entry=graph if probe=='graph' else eager;output=root/name
  base=random.choice(range(40000,59000,500))
  values=dict(DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='0',DEEPEP_WAVE_DIAGNOSTIC='1' if probe=='trace' else '0',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(port()),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=f'{base}-{base+199}',HCCL_HOST_SOCKET_PORT_RANGE=f'{base+200}-{base+399}',EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(port()),str(entry),'--check-only' if probe=='graph' else '--eager-profile','--require-clock-alignment','--combine-version','4x4','--wave-fm','urma','--wave-tokens',str(wave),'--wave-clos-owners','6','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--clock-lead-us','2000000','--clock-interval-us','10000','--output',str(output)]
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
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['combine_version']=='4x4' and r['wave_tokens']==wave for r in records)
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
