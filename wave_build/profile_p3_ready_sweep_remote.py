"""Bounded native Clos correctness acceptance; green-local evidence only."""
import datetime,json,os,random,shlex,signal,socket,subprocess,time,shutil,hashlib
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
root=Path('/root/deepep-build-validation/ep16-p3-ready-replica-sweep-8c9e19e-v1')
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
production_runtime=runtime
variants={}
for variant,replicas,publish_fence in [('replicas4',4,0),('replicas16',16,0)]:
 for diagnostic in (False,True):
  if replicas==4 and diagnostic:continue
  variant_root=root/(variant+('-timeline-build' if diagnostic else '-plain-build'))
  exec(VARIANT_PREPARE,dict(BUILD=str(build),ROOT=str(variant_root),REV=p['revision'],MANIFEST=MANIFEST,INSTRUMENT=TIMELINE_INSTRUMENT,READER=TIMELINE_READER,CANDIDATE=CANDIDATE,REPLICAS=replicas,PUBLISH_FENCE=publish_fence,DIAGNOSTIC=diagnostic))
  prepared=json.loads((variant_root/'prepare-receipt.json').read_text())
  assert prepared['status']=='PREPARED' and prepared['candidate_revision']==CANDIDATE['revision'] and prepared['ready_replicas']==replicas and prepared['publish_fence']==publish_fence
  variants[variant,'timeline' if diagnostic else 'plain']=prepared['runtimes']['wave']

eight_build=Path('/root/deepep-build-validation/ep16-p3-ready-publish-fanout-ab-8c9e19e-v1/replicas8-plain-build')
eight=json.loads((eight_build/'prepare-receipt.json').read_text())
assert eight['status']=='PREPARED' and eight['candidate_revision']==CANDIDATE['revision'] and eight['ready_replicas']==8 and eight['publish_fence']==0 and not eight['diagnostic_only']
variants['replicas8','plain']=eight['runtimes']['wave']
state=dict(status='ADMITTING',host='90.90.93.84',revision=CANDIDATE['revision'],baseline_revision=p['revision'],device_launch=False,completed=0,planned=7,cases=[],execution_mode="eager",graph=False,profiler=True,harness_base_revision=HARNESS["harness_base_revision"],settings=dict(topology="4x4",fm="urma",wave_tokens=32,clos_owners=6,warmup=5,iters=20))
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
 for bs,variant,kind in ((256,"replicas4","plain"),(256,"replicas8","plain"),(256,"replicas16","plain"),(512,"replicas4","plain"),(512,"replicas8","plain"),(512,"replicas16","plain"),(256,"replicas16","timeline")):
  clos="urma"
  mode="4x4"
  name='bs'+str(bs)+'-'+variant+'-'+kind
  runtime=variants[variant,kind]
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
  log=root/(name+'.log');case=dict(bs=bs,mode=mode,fm='urma',clos=clos,variant=variant,probe=kind,kernel_revision=CANDIDATE['revision'],status='RUNNING');state['cases'].append(case)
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
  if kind=='timeline':
   analyzer={};exec(TIMELINE_ANALYZER,analyzer)
   files=sorted(output.glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
   raw=[json.loads(f.read_text()) for f in files]
   detail=analyzer['summarize_profiles'](raw)
   (root/(name+'-timeline-summary.json')).write_text(json.dumps(detail,indent=2))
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
     off=16+wave*24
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
   (root/(name+'-compute-timeline-summary.json')).write_text(json.dumps(detail,indent=2))
   per_core={core:[] for core in range(10,56)}
   phase_rows=[]
   for records in groups.values():
    origin=min(row[4] for row in records);coord=next(row for row in records if row[2]==9)
    reducers=[row for row in records if row[2]>9]
    active=[row for row in reducers if row[16+18]>0]
    assert active
    phase_rows.append([(coord[16+7]-origin)/1000,(coord[16+20]-origin)/1000,min(row[16+20]-origin for row in active)/1000,max(row[16+20]-origin for row in active)/1000,min(row[16+21]-origin for row in active)/1000,max(row[16+21]-origin for row in active)/1000,max(row[16+23]-row[16+20] for row in active)/1000])
    for row in active:
     assert row[16+20]<=row[16+23]<=row[16+21]<=row[16+16]
     per_core[row[2]].append([(row[16+20]-origin)/1000,(row[16+23]-row[16+20])/1000,(row[16+21]-origin)/1000,row[16+22],(row[16+16]-origin)/1000,row[16+18]])
   detail['initial_probe_columns']=['s0_observed','s0_publish_return','first_probe_begin_min','first_probe_begin_max','ready_seen_min','ready_seen_max','max_first_probe_duration']
   detail['initial_probe_medians']=[round(statistics.median(row[i] for row in phase_rows),3) for i in range(7)]
   detail['probe_core_columns']=['first_probe_begin','first_probe_duration','ready_seen','probe_calls','partial_begin','partial_tasks']
   detail['probe_cores']={str(core):[round(statistics.median(row[i] for row in values),3) for i in range(6)] for core,values in per_core.items() if values}
   (root/(name+'-wave-ready-probe-summary.json')).write_text(json.dumps(detail,indent=2))
   core_keys=list(detail['probe_cores'])
   selected=core_keys[:2]+core_keys[len(core_keys)//2:len(core_keys)//2+1]+core_keys[-2:]
   case.update(initial_probe_columns=detail['initial_probe_columns'],initial_probe_medians=detail['initial_probe_medians'])
   case.update(compute_columns=detail['compute_columns'],compute_first_last=[detail['compute_waves'][0],detail['compute_waves'][-1]],tail_columns=detail['tail_columns'],tail_medians=detail['tail_medians'])
  jettys=[json.loads(f.read_text()) for f in output.glob('rank-*/jetty-inspection.json')]
  assert len(jettys)==16 and all(j['allocated']<=11 and j['active']==(9 if clos=='urma' else 3) for j in jettys)
  case.update(allocated=sorted({j['allocated'] for j in jettys}),active_jettys=sorted({j['active'] for j in jettys}))
  state['completed']+=1;save()
 else:state['status']='PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__,error=str(exc)[:250])
save()
text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
