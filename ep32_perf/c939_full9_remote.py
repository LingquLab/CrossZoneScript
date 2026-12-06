import pathlib,json,subprocess,hashlib,os,shutil,zipfile,datetime
REV='c93976d418b96ab41a710fe754ca38509233dd95'
OLD=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-c93976d418b9-host79-v1');MATRIX=pathlib.Path('/root/deepep-build-validation/c939-full9-matrix-host79-20261206-v1')/MODE;TARGET=MATRIX/('group-BS'+str(BATCH))
assert BATCH in [32,64,128] and MODE in ['mxfp8','shared','expert'] and not TARGET.exists(),'Existing S2a group; inspect before replay'
b=json.loads((OLD/'build-result.json').read_text());assert b['revision']==b['native_revision']==REV and b['reference_profile_enabled'] is False
assert b['wheel_sha256']=='ca9bcfe4cc393c8b4d906f265e6b2ad9e8cbc418e644aeba9dc67d40a78e871a'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(pathlib.Path(b['wheel']))==b['wheel_sha256']
assert b['source_parent']=='2b5499497f761d3100d1f9f0c5eeb1298e591635' and b['production_base_revision']=='2b5499497f761d3100d1f9f0c5eeb1298e591635' and b['original_A_sdk_verified'] and b['installed_runtime_matches_A'] and b['jit_sdk_headers_match_A']
assert subprocess.check_output(['git','-C',str(OLD/'source'),'rev-parse','HEAD'],text=True).strip()==REV
assert not subprocess.check_output(['git','-C',str(OLD/'source'),'diff','HEAD','--name-only'],text=True)
assert (OLD/'source/tests/elastic/ep16_smooth_reference.py').is_file(),'Same-pin Smooth oracle missing'
SDK=pathlib.Path(b['SHMEM_ROOT']);assert sha(SDK/'deepep-sdk.json')=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
installed=pathlib.Path(b['package_selected_by_test']).parent
compact_headers=b['compact_header_sha256']
assert compact_headers=={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': '59d82789e2c50204fdaa7f479c2ad26e4aa377db2ac4b21ec4b46b37093d22b0', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_quant_pipeline_recv.hpp': '4d0b478b469fc297af277303a92cab72dae1b16a363496752da42eb0f98439b9', 'include/deep_ep/impls/ep/ubx_ep16/quant_pipeline_receiver_engine.h': '0feaccab161ea70ccc75f65b2300caa5d383977ee333de8cfa8e3ebd7acf738e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant_fused.h': '941056cc68a6b0538cbcf00eae5bb3e1b9e0707b58fcbde8f32ab6ffbd9cebee', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
assert len(b['unchanged_parent_header_sha256'])==5
for name,digest in b['unchanged_parent_header_sha256'].items():
 assert digest==compact_headers[name] and hashlib.sha256(subprocess.check_output(['git','-C',str(OLD/'source'),'show','2b5499497f761d3100d1f9f0c5eeb1298e591635:deep_ep/'+name])).hexdigest()==digest
assert all(sha(installed/n)==sha(OLD/'source/deep_ep'/n)==digest for n,digest in compact_headers.items())
libs=FROZEN_LIBS
assert {n:sha(SDK/'lib'/n) for n in libs}=={n:sha(installed/'.libs'/n) for n in libs}==libs
with zipfile.ZipFile(b['wheel']) as wheel:
 for name in wheel.namelist():
  if name.startswith('deep_ep/') and (name.endswith('.so') or name.endswith('_build_info.json') or name.startswith('deep_ep/include/')):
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
assert MODE in ['mxfp8','shared','expert']
if PREDECESSOR:
 ps=json.loads(pathlib.Path(PREDECESSOR).read_text());assert ps['runs'][0]['status']=='PASS' and ps['runs'][0]['post_idle'] is True,'Required Smooth predecessor not accepted'
order=[(bs,m) for bs in [32,64,128] for m in ['mxfp8','shared','expert']];index=order.index((BATCH,MODE))
if index:
 pb,pm=order[index-1];prior=TARGET.parent.parent/pm/('group-BS'+str(pb))/'dispatch-state.json';pv=json.loads(prior.read_text());pr=pv['runs'][0]
 assert pv['revision']==REV and pr['test_artifact_acceptance']['status']=='PASS' and pr['exit']==0
 po=pathlib.Path(pr['output']);assert sha(po/'summary.json')==pr['test_artifact_acceptance']['summary_sha256'] and sha(po/'case_00000/normal/result.json')==pr['test_artifact_acceptance']['case_sha256']
assert len(expected)==85,'Frozen SDK JIT header count drift'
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
 p=subprocess.run(['/usr/bin/python3',str(checker),str(conf),'--wait-timeout','0','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Not all mapped devices idle at '+name
# Recheck all16 board mapping before launch, then process occupancy.
p=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20);(D/'mapping.txt').write_text(p.stdout);ids=[int(x.split()[0]) for x in p.stdout.splitlines() if len(x.split())>=5 and all(z.isdigit() for z in x.split()[:4])];assert sorted(ids)==list(range(16));idle('pre-idle')
assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
health=[]
for device in range(16):
 p=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=10);(D/('health-'+str(device)+'.txt')).write_text(p.stdout+p.stderr);health.append({'device':device,'exit':p.returncode,'OK':bool(re.search(r'Health Status\s*:\s*OK',p.stdout))})
(D/'health.json').write_text(json.dumps(health,indent=2));assert all(x['exit']==0 and x['OK'] for x in health),'Health not verified for all16'
helpers=R/'matrix-audit-runner';helpers.mkdir(exist_ok=False)
for name,data in AUDIT_HELPERS.items():
 target=helpers/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
testdir=helpers/'tests/elastic'
assert sha(testdir/'ep16_smooth_reference.py')=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert sha(installed/'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp')=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
env.pop('TORCH_DEVICE_BACKEND_AUTOLOAD',None)
cpu_env=dict(env,TORCH_DEVICE_BACKEND_AUTOLOAD='0',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
cpu_code="import torch,sys,runpy;assert torch.__version__=='2.11.0+cpu';runpy.run_path("+repr(str(testdir/'test_dispatch.py'))+");assert 'torch_npu' not in sys.modules;import pytest;rc=pytest.main(['-q',"+repr(str(testdir/'test_ep16_smooth_reference.py'))+"]);assert 'torch_npu' not in sys.modules;raise SystemExit(rc)"
cpu=subprocess.run([build['python'],'-c',cpu_code],env=cpu_env,capture_output=True,text=True,timeout=120)
(D/'oracle-cpu-conformance.log').write_text(cpu.stdout+cpu.stderr)
if cpu.returncode!=0 or '5 passed' not in cpu.stdout:
 print(json.dumps(dict(status='CPU_ORACLE_CONFORMANCE_FAILED_NO_DEVICE',production_revision=REV,test_revision='c93976d418b96ab41a710fe754ca38509233dd95',device_launch=False,error=(cpu.stdout+cpu.stderr)[-700:],cpu_log=str(D/'oracle-cpu-conformance.log')),separators=(',',':')));raise SystemExit(1)
# Only the CPU subprocess has backend autoload disabled; original device env unchanged.
assert env.get('TORCH_DEVICE_BACKEND_AUTOLOAD')!='0','Device environment inherited CPU probe autoload mask'

ports=[]
for _ in range(2):
 q=socket.socket();q.bind(('0.0.0.0',0));ports.append((q,q.getsockname()[1]))
master,shmem=[x[1] for x in ports];assert master!=shmem
for q,_ in ports:q.close()
name='ep16-2x8p-'+REV[:8]+'-host79-BS'+str(B)+'-'+str(time.time_ns());output=R/'outputs';args=[build['python'],str(R/'matrix-audit-runner/c939_matrix_entry.py'),'--reference-script',str(testdir/'test_ep_low_latency.py'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens',str(B),'--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','bf16','--smooth',MODE,'--correctness-repeats','3','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--clock-align-interval-us','200','--clock-align-graph-exp-prefix','100','--delay-rows','118260','--delay-cols','30720','--output-dir',str(output),'--run-name',name]
if MODE=='mxfp8':
 pos=args.index('--smooth');del args[pos:pos+2];args[args.index('--dtype')+1]='fp8'
args.extend(['--audit',str(D/'native-input-audit'),'--matrix-mode',MODE])
run={'smooth':MODE,'seed':0,'B':B,'M':256,'world':16,'status':'RUNNING','correctness':'NOT_YET_VERIFIED','command':shlex.join(args),'output':str(output/name),'cpu_affinity':test_cpus,'concurrent_build_policy':CONCURRENT_BUILD_POLICY,'started_UTC':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'run_dirty':bool(actualdirty),'wheel_sha256':build['wheel_sha256'],'native_revision':build['native_revision'],'test_revision':'c93976d418b96ab41a710fe754ca38509233dd95','master_port':master,'shmem_port':shmem};s['runs'].append(run);s['status']='RUNNING';save();(D/'launch-provenance.json').write_text(json.dumps({'revision':REV,'environment':{k:env[k] for k in ['PYTHONPATH','EP_JIT_CACHE_DIR','DEEPEP_LL_RUN_REVISION','DEEPEP_LL_RUN_DIRTY','OMP_NUM_THREADS','MKL_NUM_THREADS','ASCEND_PROF_SK_ON','ASCEND_LAUNCH_BLOCKING','debug_op_exec_trace']},'command':run['command']},indent=2))
try:
 cmd='ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args]);start=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:p=subprocess.run(['bash','--noprofile','--norc','-c',cmd],cwd=R,env=env,stdout=out,stderr=err,timeout=1240)
 run.update(exit=p.returncode,wall_seconds=time.monotonic()-start,status='EXITED');save()
 assert p.returncode==0,'Test process failed; no next B'
 report=json.loads((output/name/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and len(report['results'])==1
 case=report['results'][0];assert case['correctness']=='passed' and 'dispatch' in case
 assert report['config']['skip_perf_test'] is False and report['config']['clock_align_mode']=='graph'
 perf=case['dispatch'];ranks=perf['ranks'];assert len(ranks)==16 and sorted(x['rank'] for x in ranks)==list(range(16)) and perf['kernel_samples']==800 and all(x['samples']==50 and len(x['kernel_us'])==100 for x in ranks)
 clock=case['clock_alignment'];accept=clock['acceptance'];assert clock['performance'] is not None
 assert all(accept[k] for k in ['records_complete','all_cores_waited','no_early_release']) and accept['replays_verified']==1 and accept['count_outputs_checked']==100
 assert clock['iterations']==100 and clock['exp_prefix_repeats']==100
 rank_evidence=[]
 for rank in range(16):
  path=output/name/('case_00000/normal/clock_graph/dispatch/rank_%03d/clock_alignment.json'%rank)
  evidence=json.loads(path.read_text());summary=evidence['summary'];check=summary['acceptance']
  assert summary['performance'] is not None and summary['iterations']==100 and all(check[k] for k in ['records_complete','all_cores_waited','no_early_release']) and check['replays_verified']==1 and check['count_outputs_checked']==100
  rank_evidence.append(str(path))
 tails=[v for x in ranks for v in x['kernel_us'][-50:]]
 stats=dict(mean_us=statistics.mean(tails),p50_us=perf['p50_kernel_us'],p90_us=perf['p90_kernel_us'],p99_us=perf['p99_kernel_us'],slowest_rank_mean_us=perf['max_rank_mean_kernel_us'],max_us=max(tails))
 audits=[json.loads((D/'native-input-audit'/('rank_%03d.json'%r)).read_text()) for r in range(16)]
 expected_routes={32:'f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601',64:'59e25b858f16b15922f6205b5d017f1fb7d1b1830b4272f81701b984fa0c1280',128:'5b7eae794d98eaba60e52aa787d05157f6e8964403af768f0f83aa510226767b'}
 expected_table={'shared':'2af152d846236c33dd4c17a69057883561139e18b9bf0d1c1f0fc18bb16af64c','expert':'ef68a05cc8e7c703b354d045a7fc152f4e7289a2f169ba37fc06e621ba17f8c7'}
 assert all(a['rank']==i and a['mode']==MODE and a['B']==B and a['source_revision']==a['test_revision']==REV and a['native_logical_sha256']==a['expected_logical_sha256'] and a['route_sha256']==expected_routes[B] and a['smooth_table_sha256']==expected_table.get(MODE) for i,a in enumerate(audits))
 if MODE!='mxfp8':assert case['comparison']['smooth_table_sha256']==expected_table[MODE]
 aggregate=hashlib.sha256(''.join(a['native_logical_sha256'] for a in audits).encode()).hexdigest()
 run.update(mode=MODE,input_dtype='fp8' if MODE=='mxfp8' else 'bf16',smooth_table_sha256=expected_table.get(MODE),route_sha256=expected_routes[B],aggregate_native_sha256=aggregate,input_audit=str(D/'native-input-audit'),native_rank_hashes=[a['native_logical_sha256'] for a in audits],native_input_tensors=audits[0]['tensors'],test_revision=REV,correctness_repeats=3)
 loaded=[json.loads((output/name/('loaded_rank_%03d.json'%i)).read_text()) for i in range(16)]
 for x in loaded:
  for path,digest in x['libraries'].items():
   assert sha(pathlib.Path(path))==digest
   matches=list(installed.glob(pathlib.Path(path).name))+list((installed/'.libs').glob(pathlib.Path(path).name));assert matches and any(sha(p)==digest for p in matches),'Loaded native library differs from official wheel'
 run['native_library_hashes']={pathlib.Path(k).name:v for k,v in loaded[0]['libraries'].items()}
 run['target_jit_entry']={'mxfp8':'dispatch_jit','shared':'dispatch_smooth_jit','expert':'dispatch_smooth_compact_jit'}[MODE]
 error_files=list((output/name/'clock-observation').glob('rank_*/validation_*.error.json'));assert not error_files
 model_files=list((output/name/'clock-observation').glob('rank_*/validation_*.models.json'));assert model_files
 assert all(m['residual_validated'] is True for f in model_files for m in json.loads(f.read_text())['models'])
 assert all((pathlib.Path(p).parent/'replay_00.json').is_file() for p in rank_evidence)
 import csv
 csv_counts={i:[0,0] for i in range(16)}
 csv_paths=list((output/name).rglob('kernel_details.csv'))
 for cp in csv_paths:
  rank_match=re.search('rank_([0-9]+)',str(cp));assert rank_match,'CSV rank missing'
  rank_id=int(rank_match.group(1));assert rank_id in csv_counts
  with cp.open(encoding='utf-8-sig',newline='') as f:
   for row in csv.DictReader(f):
    normalized={k.replace(' ','').lower():v for k,v in row.items() if k};nm=normalized.get('name',normalized.get('opname',''))
    if 'clock_wait_table' in nm:csv_counts[rank_id][0]+=1
    if any(entry in nm for entry in ({'mxfp8':('dispatch_jit','dispatch_server_dedup_kernel'),'shared':('dispatch_smooth_jit',),'expert':('dispatch_smooth_compact_jit',)}[MODE])):csv_counts[rank_id][1]+=1
 assert all(v==[100,100] for v in csv_counts.values()),'Required wait/Dispatch CSV records incomplete'
 run['csv_counts_by_rank']=csv_counts
 run.update(status='PASS',correctness='passed',clock_acceptance=accept,rank_count=16,profiling=True,tail_samples=800,statistics=stats,measurement=report['measurement'],rank_clock_evidence_count=len(rank_evidence),contention='NPU pre-idle verified; postoccupancy recorded independently; CPU affinity matches baseline; '+CONCURRENT_BUILD_POLICY+'; not continuous contention proof');s['status']='PASS' if B==128 else 'PASSED_'+str(B);save()
except Exception as ex:
 s['status']='STOPPED';run['error']=type(ex).__name__+': '+str(ex)[:350];text=(D/'process.stderr').read_text(errors='replace')+'\n'+(D/'process.stdout').read_text(errors='replace');run['first_errors']=[x[:240] for x in text.splitlines() if re.search(r'error|exception|failed|assert|traceback',x,re.I)][:4];save()
artifact_pass=run.get('status')=='PASS'
run['test_artifact_acceptance']={'status':'PASS' if artifact_pass else 'FAIL','summary_sha256':sha(output/name/'summary.json') if (output/name/'summary.json').is_file() else None,'case_sha256':sha(output/name/'case_00000/normal/result.json') if (output/name/'case_00000/normal/result.json').is_file() else None}
save()
try:
 post_probe=subprocess.run(['/usr/bin/python3',str(checker),str(conf),'--wait-timeout','0','--interval','5'],capture_output=True,text=True,timeout=25)
 (D/'post-idle.json').write_text(post_probe.stdout)
 post_data=json.loads(post_probe.stdout)
except Exception as resource_error:
 post_data={'status':'indeterminate','safe_to_use':False,'error':type(resource_error).__name__}
release=split_release(artifact_pass,post_data)
run['resource_release_status']=release['resource_release_status'];run['post_idle']=release['post_idle']
if release['overall']=='STOPPED':
 s['status']='STOPPED'
 if artifact_pass:run['resource_error']='Not all mapped devices idle at post-idle; test artifact remains accepted'
save()
captures=[]
for p in sorted((output/name).glob('smooth_mismatch_rank_*.json')):
 item=json.loads(p.read_text());selected={k:item.get(k) for k in ['rank','expert','q_mismatch_elements','scale_mismatch_rows','mismatching_rows']};selected.update(path=str(p),sha256=sha(p))
 if any(p.name.endswith(('_000.json','_003.json','_001.json')) for _ in [0]):selected['first_sample']=item.get('samples',[])[:1]
 captures.append(selected)
run['mismatch_captures']=captures
observation=output/name/'clock-observation';window_files=sorted(observation.glob('rank_*/window_*.json'));model_files=sorted(observation.glob('rank_*/validation_*.models.json'));error_files=sorted(observation.glob('rank_*/validation_*.error.json'))
clock_models=[]
if model_files:
 item=json.loads(model_files[0].read_text())
 for model in item['models']:clock_models.append({k:model.get(k) for k in ['rank','residual_cycles','holdout_limit_cycles','residual_validated','rate_ppm','alpha_error_bound_ppm','anchor_error_cycles','min_round_trip_cycles','rate_resolved','rate_clamped']})
run.update(clock_observation=dict(root=str(observation),window_files=len(window_files),model_files=len(model_files),error_files=len(error_files),model_count=len(clock_models)));save()
o={'cleanup':cleanup_result,'host':'90.90.93.79','revision':REV,'status':s['status'],'run_root':str(R),'B':B,'M':256,'world':16,'run':{k:v for k,v in run.items() if k not in ['command','cpu_affinity']},'smooth':MODE,'stdout':str(D/'process.stdout'),'stderr':str(D/'process.stderr')};t=json.dumps(o,separators=(',',':'));assert len(t.encode())<18000;print(t)
if run['test_artifact_acceptance']['status']!='PASS':raise SystemExit(1)
