"""Bounded native Clos correctness acceptance; green-local evidence only."""
import datetime,json,os,random,shlex,signal,socket,subprocess,time,shutil,hashlib
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
root=Path('/root/deepep-build-validation/ep16-p3-b9eaad1-sparse-enqueue-compute-timeline-v1')
assert not root.exists(),'Preserve prior screening; inspect saved receipt without replay'
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['revision']==HARNESS['kernel_revision']
cfg=json.loads((build/'config.json').read_text())
runtime=p['runtimes']['wave'];assert runtime['revision']==p['revision']
root.mkdir();receipt=root/'screen-receipt.json'
harness_root=root/'harness'
shutil.copytree(Path(p['harness']).parents[1],harness_root/'tests',ignore=shutil.ignore_patterns('__pycache__'))
for rel,text in HARNESS['files'].items():
 target=harness_root/rel;target.write_text(text)
p['harness']=str(harness_root/'tests/ubx/test_combine.py')
assert 'NPUGraph' not in Path(p['harness']).read_text()
profile_build=root/'enqueue-profile-build'
exec(PREPARE,dict(BUILD=str(build),ROOT=str(profile_build),REV=p['revision'],MANIFEST=MANIFEST,INSTRUMENT=INSTRUMENT,READER=READER))
profile=json.loads((profile_build/'prepare-receipt.json').read_text())
assert profile['status']=='PREPARED' and profile['revision']==p['revision'] and profile['diagnostic_only'] and profile['profile_record_bytes']==544
profile_runtime=profile['runtimes']['wave']
assert profile_runtime['diagnostic_variant']=='b9eaad1_sparse_enqueue_profile'
profile_header=Path(profile_runtime['python']).parents[1]/'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp'
assert hashlib.sha256(profile_header.read_bytes()).hexdigest()==profile_runtime['diagnostic_header_sha256']
production_runtime=runtime
timeline_build=root/'compute-timeline-build'
exec(TIMELINE_PREPARE,dict(BUILD=str(build),ROOT=str(timeline_build),REV=p['revision'],MANIFEST=MANIFEST,INSTRUMENT=TIMELINE_INSTRUMENT,READER=TIMELINE_READER))
timeline=json.loads((timeline_build/'prepare-receipt.json').read_text())
assert timeline['status']=='PREPARED' and timeline['revision']==p['revision'] and timeline['profile_record_bytes']==1408
timeline_runtime=timeline['runtimes']['wave']

state=dict(status='ADMITTING',host='90.90.93.84',revision=p['revision'],device_launch=False,completed=0,planned=3,cases=[],execution_mode="eager",graph=False,profiler=True,harness_base_revision=HARNESS["harness_base_revision"],settings=dict(topology="4x4",fm="urma",wave_tokens=32,clos_owners=6,warmup=5,iters=20))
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
 for bs,clos,kind in ((256,"urma","plain"),(256,"urma","profile"),(256,"urma","timeline")):
  mode="4x4"
  name='bs'+str(bs)+'-'+mode+'-clos-'+clos+'-'+kind
  runtime=timeline_runtime if kind=='timeline' else profile_runtime if kind=='profile' else production_runtime
  reader_text=TIMELINE_READER if kind=='timeline' else READER
  instrument_text=TIMELINE_INSTRUMENT if kind=='timeline' else INSTRUMENT
  (harness_root/'tests/ubx/wave_p3_gate0_reader.py').write_text(reader_text)
  (harness_root/'tests/ubx/instrument_wave_p3_gate0.py').write_text(instrument_text)
  state.update(phase=name,status='ADMITTING');save()
  if not admit():state['status']='WAITING_FOR_IDLE';break
  output=root/name
  base=random.choice(range(40000,59000,500));master=free_port();bootstrap=free_port()
  values=dict(DEEPEP_WAVE_DIAGNOSTIC='0' if kind=='plain' else '1',DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_ROCE_CLOS_URMA='0',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(bootstrap),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=str(base)+'-'+str(base+199),HCCL_HOST_SOCKET_PORT_RANGE=str(base+200)+'-'+str(base+399),EP_JIT_CACHE_DIR=str(root/'jit-cache'))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[runtime['python'],'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(master),p['harness'],'--eager-profile','--require-clock-alignment','--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup','5','--iters','20','--perf-tail','20','--clock-lead-us','2000000','--clock-interval-us','10000','--output',str(output)]
  args+=['--combine-version',mode,'--wave-fm','urma','--wave-clos',clos,'--wave-tokens','32','--wave-clos-owners','6']
  log=root/(name+'.log');case=dict(bs=bs,mode=mode,fm='urma',clos=clos,variant=kind,status='RUNNING');state['cases'].append(case)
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
  assert all(r['correctness']=='PASS' and r['bs']==bs and r['world']==16 and r['combine_version']==mode and r['wave_fm']=='urma' and r['wave_clos']==clos and r['wave_tokens']==32 and r['wave_clos_owners']==6 for r in rows)
  obs=case.get('process_observation',{})
  assert obs.get('samples') and not obs.get('unclassified_devices') and not obs.get('unrecognized_devices'),'ISOLATION_NOT_ESTABLISHED'
  reports=list(output.glob('bs-*-rank-mean.json'));assert len(reports)==1
  report=json.loads(reports[0].read_text())
  assert report['clock_quality']=='aligned' and report['execution_mode']=='eager' and report['samples']==20 and report['bs']==bs and report['world']==16 and report['combine_version']==mode and report['wave_fm']=='urma' and report['wave_clos']==clos and report['wave_tokens']==32 and report['wave_clos_owners']==6
  case.update(status='PASS',correctness_ranks=16,mean_us=report['slow_mean_us'],med_us=report['med_mean_us'],p99_us=report['slow_p99_us'],clock_quality=report['clock_quality'])
  if kind=='profile':
   import sys,types,statistics
   module=types.ModuleType('instrument_wave_p3_gate0');exec(INSTRUMENT,module.__dict__);sys.modules[module.__name__]=module
   analyzer={};exec(ANALYZER,analyzer)
   files=sorted(output.glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
   profiles=[json.loads(f.read_text()) for f in files]
   for evidence in profiles:
    for values in evidence['records']:
     raw=dict(zip(module.FIELDS,values))
     if raw['core']<9:
      assert raw['enq_calls']==raw['send_rows']==raw['flush_rows'],'WQE row accounting mismatch'
      assert raw['flush_calls']==raw['vf_calls'],'Flush/VF accounting mismatch'
   detail=analyzer['summarize_profiles'](profiles)
   fields=module.FIELDS;groups={}
   for evidence in profiles:
    for values in evidence['records']:
     row=dict(zip(fields,values));groups.setdefault((row['rank'],row['epoch']),[]).append(row)
   selected={role:[] for role in ('fm0','fm1','fm2','clos','coord','reduce')}
   totals=[]
   for records in groups.values():
    for core in range(3):selected['fm'+str(core)].append(next(v for v in records if v['core']==core))
    selected['clos'].append(max((v for v in records if 3<=v['core']<9),key=lambda v:v['role_end']-v['role_begin']))
    selected['coord'].append(next(v for v in records if v['core']==9))
    selected['reduce'].append(max((v for v in records if v['core']>9),key=lambda v:v['role_end']-v['role_begin']))
    totals.append({key:sum(v[key] for v in records) for key in ('send_rows','partial_tasks','final_tasks','input_rows','enq_calls','flush_calls','flush_rows','sq_wraps','vf_calls','guard_quiets','enq_samples')})
   columns=['duration','send0','send1','quiet','send_enqueue','send_publish','incoming_poll','partial_poll','partial_compute_issue','final_compute_issue','scan_s0','scan_s1','partial_join','credit_join','send_rows','partial_tasks','final_tasks','input_rows','enq_find','enq_fill','flush_guard','flush_build','flush_sq_copy_wait','flush_doorbell','enq_calls','flush_calls','flush_rows','sq_wraps','vf_calls','guard_quiets','enq_samples','copy_issue','copy_wait']
   role_summary={}
   for role,records in selected.items():
    role_summary[role]=[round(statistics.median((v['end']-v['begin'])/1000 if key=='duration' else v[key] if key in ('send_rows','partial_tasks','final_tasks','input_rows','enq_calls','flush_calls','flush_rows','sq_wraps','vf_calls','guard_quiets','enq_samples') else v[key]/1000 for v in records),3) for key in columns]
   detail.update(columns_compact=columns,roles_compact=role_summary,total_counts={key:statistics.median(v[key] for v in totals) for key in totals[0]})
   (root/(name+'-bottleneck-summary.json')).write_text(json.dumps(detail,indent=2))
   case.update(stage_columns=columns,stages=role_summary,total_counts=detail['total_counts'])
  if kind=='timeline':
   analyzer={};exec(TIMELINE_ANALYZER,analyzer)
   files=sorted(output.glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
   raw=[json.loads(f.read_text()) for f in files]
   detail=analyzer['summarize_profiles'](raw)
   (root/'timeline-summary.json').write_text(json.dumps(detail,indent=2))
   import statistics
   groups={}
   for evidence in raw:
    for row in evidence['records']:groups.setdefault((row[1],row[0]),[]).append(row)
   wave_rows=[[] for _ in range(8)];tails=[]
   for records in groups.values():
    origin=min(row[4] for row in records);coord=next(row for row in records if row[2]==9);c0=next(row for row in records if row[2]==0)
    reducers=[row for row in records if row[2]>9]
    tails.append([(max(row[12] for row in reducers)-origin)/1000,(max(row[15] for row in reducers)-origin)/1000,(c0[14]-origin)/1000,(max(row[5] for row in records)-origin)/1000])
    for wave in range(8):
     off=16+wave*20
     active=[row for row in reducers if row[off+18]>0]
     finals=[row for row in reducers if row[off+19]>0]
     assert active and finals
     for row in active:assert row[off+16]<=row[off+4]
     for row in finals:assert row[off+17]<=row[off+6]
     wave_rows[wave].append([(coord[off+7]-origin)/1000,min(row[off+16]-origin for row in active)/1000,max(row[off+16]-origin for row in active)/1000,max(row[off+4]-row[off+16] for row in active)/1000,max(row[off+5] for row in reducers)/1000-origin/1000,(coord[off+8]-origin)/1000,min(row[off+17]-origin for row in finals)/1000,max(row[off+17]-origin for row in finals)/1000,max(row[off+6]-row[off+17] for row in finals)/1000])
   detail['compute_columns']=['s0_observed','partial_begin_first','partial_begin_last','max_partial_range_issue','partial_marker_last','s1_observed','final_begin_first','final_begin_last','max_final_range_issue']
   detail['compute_waves']=[[round(statistics.median(row[i] for row in values),3) for i in range(9)] for values in wave_rows]
   detail['tail_columns']=['reduce_output_drain_last','consumer_done_last','credit_join_end','kernel_end']
   detail['tail_medians']=[round(statistics.median(row[i] for row in tails),3) for i in range(4)]
   (root/'compute-timeline-summary.json').write_text(json.dumps(detail,indent=2))
   case.update(compute_columns=detail['compute_columns'],compute_waves=detail['compute_waves'],tail_columns=detail['tail_columns'],tail_medians=detail['tail_medians'])
  jettys=[json.loads(f.read_text()) for f in output.glob('rank-*/jetty-inspection.json')]
  assert len(jettys)==16 and all(j['allocated']<=11 and j['active']==(9 if clos=='urma' else 3) for j in jettys)
  case.update(allocated=sorted({j['allocated'] for j in jettys}),active_jettys=sorted({j['active'] for j in jettys}))
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save()
for case in state['cases']:
 if 'stages' in case:
  indices=[case['stage_columns'].index(k) for k in ('send0','send_enqueue','enq_find','enq_fill','enq_samples','flush_sq_copy_wait','copy_issue','copy_wait','flush_calls','flush_rows')]
  case['stages']={role:[values[i] for i in indices] for role,values in case['stages'].items() if role in ('fm0','fm1','fm2','clos')}
  case['stage_columns']=['send0','send_enqueue','enq_find','enq_fill','enq_samples','flush_sq_copy_wait','copy_issue','copy_wait','flush_calls','flush_rows']
text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
