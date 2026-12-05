import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics
R=pathlib.Path(CANDIDATE_ROOT);REV=CANDIDATE_REV;B=BATCH
if PREDECESSOR_ROOT is not None:
 predecessor=json.loads((pathlib.Path(PREDECESSOR_ROOT)/'dispatch-state.json').read_text());assert predecessor['status'] in ['PASS','PASSED_32'] and any(x['B']==32 and x['status']=='PASS' for x in predecessor['runs']),'Predecessor BS32 device checks incomplete or failed'
assert B==32,'BS32 priority; larger B deferred'
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24,'CPU isolation unavailable';test_cpus=affinity[:-4];os.sched_setaffinity(0,test_cpus)
assert B in [32,64,128];build=json.loads((R/'build-result.json').read_text());assert build['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and build['revision']==REV
assert build['original_A_sdk_verified'] and build['installed_runtime_matches_A'] and build['jit_sdk_headers_match_A']
assert build['sdk_manifest_sha256']=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
assert hashlib.sha256((pathlib.Path(build['SHMEM_ROOT'])/'deepep-sdk.json').read_bytes()).hexdigest()==build['sdk_manifest_sha256']
state=R/'dispatch-state.json';s=json.loads(state.read_text()) if state.exists() else {'revision':REV,'native_revision':REV,'host':'90.90.93.188','runs':[],'status':'READY'}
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
helpers=R/'same-input-perf-runner';helpers.mkdir(exist_ok=False)
for name,data in AUDIT_HELPERS.items():(helpers/name).write_bytes(data)
conflicts=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  a=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(a).decode(errors='replace');exe=pathlib.Path(a[0].decode(errors='replace')).name if a else ''
  if exe in ['bisheng','ccec','ninja','cmake','make'] or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel'])):conflicts.append(int(proc.name))
 except OSError:pass
assert not conflicts,'Concurrent host188 build: '+str(conflicts)

ports=[]
for _ in range(2):
 q=socket.socket();q.bind(('0.0.0.0',0));ports.append((q,q.getsockname()[1]))
master,shmem=[x[1] for x in ports];assert master!=shmem
for q,_ in ports:q.close()
name='ep16-2x8p-'+REV[:8]+'-host188-BS'+str(B)+'-'+str(time.time_ns());output=R/'outputs';args=[build['python'],str(R/'same-input-perf-runner/crosshost_same_input_perf.py'),'--reference-script',str(source/'tests/elastic/test_ep_low_latency.py'),'--audit',str(D/'initial-native-input-audit'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.188','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.188:'+str(shmem),'--num-tokens',str(B),'--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--clock-align-interval-us','200','--clock-align-graph-exp-prefix','100','--delay-rows','118260','--delay-cols','30720','--output-dir',str(output),'--run-name',name]
run={'B':B,'M':256,'world':16,'status':'RUNNING','correctness':'NOT_YET_VERIFIED','command':shlex.join(args),'output':str(output/name),'cpu_affinity':test_cpus,'concurrent_build_policy':CONCURRENT_BUILD_POLICY,'started_UTC':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'run_dirty':bool(actualdirty),'wheel_sha256':build['wheel_sha256'],'native_revision':build['native_revision'],'test_revision':REV,'master_port':master,'shmem_port':shmem};s['runs'].append(run);s['status']='RUNNING';save();(D/'launch-provenance.json').write_text(json.dumps({'revision':REV,'environment':{k:env[k] for k in ['PYTHONPATH','EP_JIT_CACHE_DIR','DEEPEP_LL_RUN_REVISION','DEEPEP_LL_RUN_DIRTY','OMP_NUM_THREADS','MKL_NUM_THREADS','ASCEND_PROF_SK_ON','ASCEND_LAUNCH_BLOCKING','debug_op_exec_trace']},'command':run['command']},indent=2))
try:
 cmd='ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args]);start=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:p=subprocess.run(['bash','--noprofile','--norc','-c',cmd],cwd=R,env=env,stdout=out,stderr=err,timeout=1240)
 run.update(exit=p.returncode,wall_seconds=time.monotonic()-start,status='EXITED');save();idle('post-idle');run['post_idle']=True;save()
 assert p.returncode==0,'Test process failed; no next B'
 report=json.loads((output/name/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and len(report['results'])==1
 case=report['results'][0];assert case['correctness']=='passed';perf=case['dispatch'];ranks=perf['ranks'];assert len(ranks)==16 and sorted(x['rank'] for x in ranks)==list(range(16)) and perf['kernel_samples']==800 and all(x['samples']==50 and len(x['kernel_us'])==100 for x in ranks)
 clock=case['clock_alignment'];accept=clock['acceptance'];assert all(accept[k] for k in ['records_complete','all_cores_waited','no_early_release']) and accept['replays_verified']==1
 tails=[v for x in ranks for v in x['kernel_us'][-50:]];stats={'mean_us':statistics.mean(tails),'p50_us':perf['p50_kernel_us'],'p90_us':perf['p90_kernel_us'],'p99_us':perf['p99_kernel_us'],'max_us':max(tails),'slowest_rank_mean_us':perf['max_rank_mean_kernel_us']}
 run.update(native_input_sha256='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9',native_input_admission='initial correctness native bytes, agree before native; no D2H in sampled graph',status='PASS',correctness='passed',clock_acceptance=accept,rank_count=16,tail_samples=800,statistics=stats,measurement=report['measurement'],contention='NPU pre/post idle; CPU affinity matches baseline; '+CONCURRENT_BUILD_POLICY+'; not continuous contention proof');s['status']='PASS' if B==128 else 'PASSED_'+str(B);save()
except Exception as ex:
 s['status']='STOPPED';run['error']=type(ex).__name__+': '+str(ex)[:350];text=(D/'process.stderr').read_text(errors='replace')+'\n'+(D/'process.stdout').read_text(errors='replace');run['first_errors']=[x[:240] for x in text.splitlines() if re.search(r'error|exception|failed|assert|traceback',x,re.I)][:4];save()
o={'host':'90.90.93.188','revision':REV,'status':s['status'],'run_root':str(R),'B':B,'M':256,'world':16,'run':{k:v for k,v in run.items() if k not in ['command','cpu_affinity']},'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')};t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
if s['status']=='STOPPED':raise SystemExit(1)
