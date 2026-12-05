import pathlib,json,subprocess,hashlib,os,shutil,zipfile,datetime
REV='4ff6aa1eb3d3a3936316c9deb0ae3403e22eb538'
OLD=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-4ff6aa1eb3d3-host79-v1');MATRIX=pathlib.Path('/root/deepep-build-validation/s2a-startup-bs32-128-host79-20261205-attempt2-v1');TARGET=MATRIX/('group-BS'+str(BATCH))
assert BATCH in [32,128] and not TARGET.exists(),'Existing S2a group; inspect before replay'
ATTEMPT1=pathlib.Path('/root/deepep-build-validation/s2a-startup-bs32-128-host79-20261205-v1/group-BS32');old_state=json.loads((ATTEMPT1/'dispatch-state.json').read_text());assert old_state['status']=='STOPPED' and old_state['runs'][-1]['post_idle'] is True,'Original failed attempt identity changed'
assert not (TARGET/'dispatch-state.json').exists(),'Never replay attempt2'
if BATCH==128:
 prior=json.loads((MATRIX/'group-BS32/dispatch-state.json').read_text());assert prior['status']=='PASSED_32' and len(prior['runs'])==1 and prior['runs'][0]['status']=='PASS' and prior['runs'][0]['post_idle'] is True,'S2a BS32 not fully accepted'
BASE=pathlib.Path('/root/deepep-build-validation/best-3bcc-bs32-64-128-host79-20261205-v1')/('group-BS'+str(BATCH));baseline=json.loads((BASE/'dispatch-state.json').read_text())
assert baseline['status'] in ['PASSED_32','PASS'] and len(baseline['runs'])==1 and baseline['runs'][0]['status']=='PASS' and baseline['runs'][0]['post_idle'] is True,'Fresh same-host baseline incomplete'
b=json.loads((OLD/'build-result.json').read_text());assert b['revision']==b['native_revision']==REV and b['reference_profile_enabled'] is False
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert b['wheel_sha256']=='f91f78874de02bfafb281408b49c73fee796f8ab01801a5c2d4bb17f822314bb' and sha(pathlib.Path(b['wheel']))==b['wheel_sha256']
assert b['source_parent']=='3bcc45d9a1601d7e46a472120f4a5128f084d2b8' and b['original_A_sdk_verified'] and b['installed_runtime_matches_A'] and b['jit_sdk_headers_match_A']
assert subprocess.check_output(['git','-C',str(OLD/'source'),'rev-parse','HEAD'],text=True).strip()==REV
assert not subprocess.check_output(['git','-C',str(OLD/'source'),'diff','HEAD','--name-only'],text=True)
SDK=pathlib.Path(b['SHMEM_ROOT']);assert sha(SDK/'deepep-sdk.json')=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
installed=pathlib.Path(b['package_selected_by_test']).parent
libs=FROZEN_LIBS
assert {n:sha(SDK/'lib'/n) for n in libs}=={n:sha(installed/'.libs'/n) for n in libs}==libs
with zipfile.ZipFile(b['wheel']) as wheel:
 for name in wheel.namelist():
  if name.startswith('deep_ep/') and (name.endswith('.so') or name.endswith('_build_info.json')):
   assert hashlib.sha256(wheel.read(name)).hexdigest()==sha(installed.parent/name),'Installed native identity differs: '+name
headers=lambda root:{str(p.relative_to(root)):sha(p) for p in root.rglob('*') if p.is_file() and p.suffix in ['.h','.hpp','.inc']}
expected={}
for part in ['include','src']:
 root=SDK/part
 if root.exists():expected.update({part+'/'+k:v for k,v in headers(root).items()})
assert expected and headers(installed/'_kernel_src/shmem')==expected

import shlex
raw_env=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(OLD/'environment-installed.sh'))+' >/dev/null\nenv -0']);probe_env=dict(x.split('=',1) for x in raw_env.decode().split('\0') if '=' in x)
probe_code="import runpy,pathlib,torch;h=runpy.run_path("+repr(str(OLD/'source/tests/elastic/test_dispatch.py'))+");p=h['_import_installed_deep_ep']();assert str(pathlib.Path(p.__file__).resolve())=="+repr(b['package_selected_by_test'])+";from deep_ep._native import require_native;n=require_native('best matrix identity');assert n.low_latency_reference_profile_enabled is False;assert not torch.npu.is_initialized()"
probe=subprocess.run([b['python'],'-c',probe_code],env=probe_env,capture_output=True,text=True,timeout=60);assert probe.returncode==0,'Official installed native REF OFF identity check failed: '+probe.stderr[-250:]

conflicts=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  a=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(a).decode(errors='replace');exe=pathlib.Path(a[0].decode(errors='replace')).name if a else ''
  if exe in ['bisheng','ccec','ninja','cmake','make'] or 'test_ep_low_latency.py' in cmd or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel'])):conflicts.append(int(proc.name))
 except OSError:pass
assert not conflicts,'Concurrent host79 build/device experiment present; leave untouched: '+str(conflicts)
TARGET.mkdir(parents=True);(TARGET/'source').symlink_to(OLD/'source',target_is_directory=True)
for name in ['check_npu_status.py','env_list.json','environment-installed.sh']:shutil.copy2(OLD/name,TARGET/name)
(TARGET/'prompt-jit-cache/packages').mkdir(parents=True)
b.update(root=str(TARGET),reused_official_wheel=True,original_build_root=str(OLD),fresh_run_JIT_cache_empty=True)
(TARGET/'build-result.json').write_text(json.dumps(b,indent=2));(TARGET/'matrix-identity.json').write_text(json.dumps(dict(revision=REV,wheel_sha256=b['wheel_sha256'],sdk_manifest_sha256=sha(SDK/'deepep-sdk.json'),runtime_hashes=libs,jit_header_count=len(expected),independent_jit=str(TARGET/'prompt-jit-cache/packages'),num_tokens=BATCH,checked_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2))
CANDIDATE_ROOT=str(TARGET);CANDIDATE_REV=REV

import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics
R=pathlib.Path(CANDIDATE_ROOT);REV=CANDIDATE_REV;B=BATCH
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24,'CPU isolation unavailable';test_cpus=affinity[:-4];os.sched_setaffinity(0,test_cpus)
assert B in [32,64,128];build=json.loads((R/'build-result.json').read_text());assert build['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and build['revision']==REV
state=R/'dispatch-state.json';s=json.loads(state.read_text()) if state.exists() else {'revision':REV,'native_revision':REV,'host':'90.90.93.79','runs':[],'status':'READY'}
assert s['status'] in ['READY','PASSED_32','PASSED_64'] and not s['runs'],'Unknown/active/completed work must not replay'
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
helpers=R/'matrix-audit-runner';helpers.mkdir(exist_ok=False)
for name,data in AUDIT_HELPERS.items():(helpers/name).write_bytes(data)
ports=[]
for _ in range(2):
 q=socket.socket();q.bind(('0.0.0.0',0));ports.append((q,q.getsockname()[1]))
master,shmem=[x[1] for x in ports];assert master!=shmem
for q,_ in ports:q.close()
name='ep16-2x8p-'+REV[:8]+'-host79-BS'+str(B)+'-'+str(time.time_ns());output=R/'outputs';args=[build['python'],str(R/'matrix-audit-runner/s2a_attempt2_input_audit.py'),'--reference-script',str(source/'tests/elastic/test_ep_low_latency.py'),'--audit',str(D/'initial-native-input-audit'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens',str(B),'--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--clock-align-interval-us','200','--clock-align-graph-exp-prefix','100','--delay-rows','118260','--delay-cols','30720','--output-dir',str(output),'--run-name',name]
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
 audits=[json.loads((D/'initial-native-input-audit'/('rank_%03d'%r)/'admission.json').read_text()) for r in range(16)]
 assert len({a['logical_sha256'] for a in audits})==len({a['route_sha256'] for a in audits})==1
 run.update(logical_sha256=audits[0]['logical_sha256'],route_sha256=audits[0]['route_sha256'],input_audit=str(D/'initial-native-input-audit'),jit_cache=str(R/'prompt-jit-cache/packages'),reused_official_wheel=True)
 run.update(status='PASS',correctness='passed',clock_acceptance=accept,rank_count=16,tail_samples=800,statistics=stats,measurement=report['measurement'],contention='NPU pre/post idle; CPU affinity matches baseline; '+CONCURRENT_BUILD_POLICY+'; not continuous contention proof');s['status']='PASS' if B==128 else 'PASSED_'+str(B);save()
except Exception as ex:
 s['status']='STOPPED';run['error']=type(ex).__name__+': '+str(ex)[:350];text=(D/'process.stderr').read_text(errors='replace')+'\n'+(D/'process.stdout').read_text(errors='replace');run['first_errors']=[x[:240] for x in text.splitlines() if re.search(r'error|exception|failed|assert|traceback',x,re.I)][:4];save()
observation=output/name/'clock-observation'
models=sorted(observation.glob('rank_*/validation_*.models.json'));windows=sorted(observation.glob('rank_*/window_*.json'));errors=sorted(observation.glob('rank_*/validation_*.error.json'))
rank2=[]
for f in models:
 item=json.loads(f.read_text())
 for model in item['models']:
  if model.get('rank')==2:
   rank2.append(dict(file=str(f),phase=item['phase'],replay_id=item['replay_id'],fields={k:model.get(k) for k in ['residual_cycles','holdout_limit_cycles','residual_validated','alpha','rate_ppm','alpha_error_num','alpha_error_den','anchor_error_cycles','alpha_error_bound_ppm','rate_resolved','rate_clamped','min_round_trip_cycles','holdout_window','valid_samples','rejected_samples']},windows=model.get('windows')))
 if len(rank2)>=3:break
run.update(clock_observation=dict(root=str(observation),window_files=len(windows),model_files=len(models),error_files=len(errors),rank2=rank2));save()
o={'host':'90.90.93.79','revision':REV,'status':s['status'],'run_root':str(R),'B':B,'M':256,'world':16,'run':{k:v for k,v in run.items() if k not in ['command','cpu_affinity']},'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')};t=json.dumps(o,separators=(',',':'));assert len(t.encode())<16000;print(t)
if s['status']=='STOPPED':raise SystemExit(1)
