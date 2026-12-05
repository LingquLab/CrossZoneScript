import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics
R=pathlib.Path(CANDIDATE_ROOT);REV=CANDIDATE_REV;B=BATCH
predecessor=json.loads((pathlib.Path(PREDECESSOR_ROOT)/'dispatch-state.json').read_text());assert predecessor['status'] in ['PASS','PASSED_32'] and any(x['B']==32 and x['status']=='PASS' for x in predecessor['runs']),'Predecessor BS32 device checks incomplete or failed'
assert B==32,'BS32 priority; larger B deferred'
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24,'CPU isolation unavailable';test_cpus=affinity[:-4];os.sched_setaffinity(0,test_cpus)
assert B in [32,64,128];build=json.loads((R/'build-result.json').read_text());assert build['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and build['revision']==REV
assert build['revision']=='b1d6ceb198de86c17b5c174259d6de0755fe3213' and build['test_revision']==build['revision']
assert build['new_sdk_manifest_sha256']=='3c2e0abea9d72e0f1a61a77ebee053bdff3b3c57d138e910e85a31f7a5bc1092'
assert build['cpu_linkage']['status']=='CPU_NATIVE_LINKAGE_PASS' and build['cpu_linkage']['npu_initialized'] is False
assert build['jit_headers_match_selected_sdk'] is True and build['jit_header_difference_count']==0
state=R/'dispatch-state.json';s=json.loads(state.read_text()) if state.exists() else {'revision':REV,'native_revision':REV,'host':'90.90.93.79','runs':[],'status':'READY'}
assert s['status'] in ['READY','PASSED_32','PASSED_64'] and [x['B'] for x in s['runs']]==[32,64,128][:[32,64,128].index(B)],'Unknown/active/completed work must not replay'
D=R/('BS'+str(B));D.mkdir(exist_ok=False)
def save():state.write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(pathlib.Path(build['wheel']))==build['wheel_sha256'];source=R/'source';tracked=subprocess.check_output(['git','-C',str(source),'diff','HEAD','--name-only'],text=True);assert not tracked
actualdirty=subprocess.check_output(['git','-C',str(source),'status','--porcelain','--untracked-files=normal'],text=True);(D/'source-status.txt').write_text(actualdirty)
# Build-created untracked links remain explicitly dirty; never relabel installed revision.
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','DEEPEP_UBX_RDMA_GID_INDEX']:env.pop(k,None)
env.update(DEEPEP_LL_RUN_REVISION=REV,DEEPEP_LL_RUN_DIRTY='1' if actualdirty else '0',PYTHONPATH=str(R),PYTHONFAULTHANDLER='1',PYTHONUNBUFFERED='1',EP_JIT_CACHE_DIR=str(R/'prompt-jit-cache/packages'),OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0')
checker=R/'check_npu_status.py';conf=R/'env_list.json'
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(checker),str(conf),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Not all mapped devices idle at '+name
# Recheck all16 board mapping before launch, then process occupancy.
p=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20);(D/'mapping.txt').write_text(p.stdout);ids=[int(x.split()[0]) for x in p.stdout.splitlines() if len(x.split())>=5 and all(z.isdigit() for z in x.split()[:4])];assert sorted(ids)==list(range(16));idle('pre-idle')
assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
health=[]
for device in range(16):
 p=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10);(D/('health-'+str(device)+'.txt')).write_text(p.stdout+p.stderr);health.append({'device':device,'exit':p.returncode,'OK':bool(re.search(r'Health Status\s*:\s*OK',p.stdout))})
(D/'health.json').write_text(json.dumps(health,indent=2));assert all(x['exit']==0 and x['OK'] for x in health),'Health not verified for all16'
ports=[]
for _ in range(2):
 q=socket.socket();q.bind(('0.0.0.0',0));ports.append((q,q.getsockname()[1]))
master,shmem=[x[1] for x in ports];assert master!=shmem
for q,_ in ports:q.close()
name='ep16-2x8p-'+REV[:8]+'-host79-BS'+str(B)+'-'+str(time.time_ns());output=R/'outputs';args=[build['python'],str(source/'tests/elastic/test_ep_low_latency.py'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens',str(B),'--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--clock-align-interval-us','200','--clock-align-graph-exp-prefix','100','--delay-rows','118260','--delay-cols','30720','--output-dir',str(output),'--run-name',name]
run={'B':B,'M':256,'world':16,'status':'RUNNING','correctness':'NOT_YET_VERIFIED','command':shlex.join(args),'output':str(output/name),'cpu_affinity':test_cpus,'concurrent_build_policy':CONCURRENT_BUILD_POLICY,'started_UTC':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'run_dirty':bool(actualdirty),'wheel_sha256':build['wheel_sha256'],'native_revision':build['native_revision'],'test_revision':REV,'master_port':master,'shmem_port':shmem};s['runs'].append(run);s['status']='RUNNING';save();(D/'launch-provenance.json').write_text(json.dumps({'revision':REV,'environment':{k:env[k] for k in ['PYTHONPATH','EP_JIT_CACHE_DIR','DEEPEP_LL_RUN_REVISION','DEEPEP_LL_RUN_DIRTY','OMP_NUM_THREADS','MKL_NUM_THREADS','ASCEND_PROF_SK_ON','ASCEND_LAUNCH_BLOCKING','debug_op_exec_trace']},'command':run['command']},indent=2))
flag_proof=json.loads((R/'native-compile-flags.json').read_text())
flag_changes=[dict(entry=k,old=flag_proof['old'].get(k),new=flag_proof['new'].get(k)) for k in sorted(set(flag_proof['old'])|set(flag_proof['new'])) if flag_proof['old'].get(k)!=flag_proof['new'].get(k)]
run.update(sdk_manifest_sha256=build['new_sdk_manifest_sha256'],compile_flag_changes=flag_changes,jit_header_difference_count=0);save()
expected_runtime={name:item['sha256'] for name,item in build['cpu_linkage']['loaded_runtime'].items()}
worker_maps={};map_errors=[]
def observe_initial_worker_maps():
 if len(worker_maps)>=16:return
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit() or proc.name in worker_maps:continue
  try:
   command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
   if build['python'] not in command or 'spawn_main' not in command:continue
   loaded={}
   for line in (proc/'maps').read_text().splitlines():
    parts=line.split(maxsplit=5)
    if len(parts)!=6 or not parts[5].startswith('/'):continue
    path=pathlib.Path(parts[5].removesuffix(' (deleted)')).resolve()
    if path.name not in expected_runtime:continue
    loaded[path.name]=dict(path=str(path),sha256=sha(path))
   if set(loaded)!=set(expected_runtime):continue
   expected_dir=pathlib.Path(build['package_selected_by_test']).parent/'.libs'
   if not all(pathlib.Path(v['path']).parent==expected_dir and v['sha256']==expected_runtime[k] for k,v in loaded.items()):map_errors.append(proc.name)
   worker_maps[proc.name]=loaded
  except (OSError,ValueError):pass
try:
 cmd='ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args]);start=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:
  p=subprocess.Popen(['bash','--noprofile','--norc','-c',cmd],cwd=R,env=env,stdout=out,stderr=err)
  while p.poll() is None and len(worker_maps)<16:
   observe_initial_worker_maps()
   if time.monotonic()-start>1240:raise TimeoutError('Owned test exceeded bounded runtime')
   if len(worker_maps)<16:time.sleep(.5)
  p.wait(timeout=max(1,1240-(time.monotonic()-start)))
 (D/'worker-runtime-maps.json').write_text(json.dumps(dict(worker_maps=worker_maps,mismatch_pids=map_errors,scope='Initial worker library load observations; polling stops once all16 mapped, no test-source/perf instrumentation change'),indent=2))
 run.update(exit=p.returncode,wall_seconds=time.monotonic()-start,status='EXITED');save();idle('post-idle');run['post_idle']=True;save()
 assert p.returncode==0,'Test process failed; no next B'
 assert len(worker_maps)==16 and not map_errors,'Actual worker runtime mapping incomplete or mismatched; do not accept SDK comparison'
 run.update(worker_runtime_map_count=16,worker_runtime_map_evidence=str(D/'worker-runtime-maps.json'));save()
 report=json.loads((output/name/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and len(report['results'])==1
 case=report['results'][0];assert case['correctness']=='passed';perf=case['dispatch'];ranks=perf['ranks'];assert len(ranks)==16 and sorted(x['rank'] for x in ranks)==list(range(16)) and perf['kernel_samples']==800 and all(x['samples']==50 and len(x['kernel_us'])==100 for x in ranks)
 clock=case['clock_alignment'];accept=clock['acceptance'];assert all(accept[k] for k in ['records_complete','all_cores_waited','no_early_release']) and accept['replays_verified']==1
 tails=[v for x in ranks for v in x['kernel_us'][-50:]];stats={'mean_us':statistics.mean(tails),'p50_us':perf['p50_kernel_us'],'p90_us':perf['p90_kernel_us'],'p99_us':perf['p99_kernel_us'],'max_us':max(tails),'slowest_rank_mean_us':perf['max_rank_mean_kernel_us']}
 run.update(status='PASS',correctness='passed',clock_acceptance=accept,rank_count=16,tail_samples=800,statistics=stats,measurement=report['measurement'],contention='NPU pre/post idle; CPU affinity matches baseline; '+CONCURRENT_BUILD_POLICY+'; not continuous contention proof');s['status']='PASS' if B==128 else 'PASSED_'+str(B);save()
except Exception as ex:
 s['status']='STOPPED';run['error']=type(ex).__name__+': '+str(ex)[:350];text=(D/'process.stderr').read_text(errors='replace')+'\n'+(D/'process.stdout').read_text(errors='replace');run['first_errors']=[x[:240] for x in text.splitlines() if re.search(r'error|exception|failed|assert|traceback',x,re.I)][:4];save()
o={'host':'90.90.93.79','revision':REV,'status':s['status'],'run_root':str(R),'B':B,'M':256,'world':16,'run':{k:v for k,v in run.items() if k not in ['command','cpu_affinity']},'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')};t=json.dumps(o,separators=(',',':'));assert len(t.encode())<12000;print(t)
if s['status']=='STOPPED':raise SystemExit(1)
