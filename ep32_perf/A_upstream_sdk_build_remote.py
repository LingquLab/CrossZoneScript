"""Bounded source-fused preflight: occupancy and P04 owned-process absence only."""
import pathlib,json,os,subprocess
PREFLIGHT=pathlib.Path('/root/deepep-build-validation/ep16-A-upstream-sdk-preflight-host79-v1')
assert not PREFLIGHT.exists(),'Existing preflight: inspect before repeating build'
PREFLIGHT.mkdir()
BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-586caf8b9489-host79-v1')
def source_fused_idle(name):
 probe=subprocess.run(['/usr/bin/python3',str(BASE/'check_npu_status.py'),str(BASE/'env_list.json'),'--wait-timeout','0'],capture_output=True,text=True,timeout=45)
 (PREFLIGHT/(name+'.json')).write_text(probe.stdout)
 assert probe.returncode==0 and json.loads(probe.stdout)['safe_to_use'],'Occupancy busy or unknown at '+name
conflicts=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  argv=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(argv).decode(errors='replace');exe=pathlib.Path(argv[0].decode(errors='replace')).name if argv else ''
  p04=('/P04-' in cmd and 'deepep-build-validation' in cmd) or ('test_ep16_preready_diagnostic.py' in cmd) or ('ep16-deepep-input-08449b908978-host79-v1' in cmd)
  build=exe in ['bisheng','ccec','ninja','cmake','make'] or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel']))
  tilexr_active='ep16-direct-first-deepep-input-76f1b450b7c7' in cmd
  if p04 or build or tilexr_active:conflicts.append(int(proc.name))
 except OSError:pass
assert not conflicts,'Existing owned experiment or concurrent build present; leave it untouched: '+str(conflicts)
source_fused_idle('pre-build-idle')
os.environ['DEEPEP_EP16_PREREADY_DIAGNOSTIC']='OFF'
os.environ['DEEPEP_EP16_RECEIVER_DIAGNOSTIC']='OFF'

OLD=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-b1d6ceb198de-host79-v1');old_build=json.loads((OLD/'build-result.json').read_text())
comparison=json.loads(pathlib.Path('/root/deepep-build-validation/A-sdk-comparison-b1d6-896-host79-v1/comparison-state.json').read_text())
assert comparison['status']=='SDK_DIFFERENT_COMPATIBLE' and comparison['source_revision']=='b1d6ceb198de86c17b5c174259d6de0755fe3213'
assert all(x['original_python_validator'] and x['original_cmake_dependencies'] for x in comparison['admissions'])
assert not list(pathlib.Path('/root/deepep-build-validation/ep16-A-b1d6ceb198de-upstream-sdk-host79-v1').glob('build-result.json'))

import pathlib,json,subprocess,os,shlex,shutil,hashlib,traceback
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;build_cpus=affinity[-4:];os.sched_setaffinity(0,build_cpus);os.nice(15)
R=pathlib.Path('/root/deepep-build-validation/ep16-A-b1d6ceb198de-upstream-sdk-host79-v1');PARENT=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1');assert not R.exists(),'Inspect prior state before replay';R.mkdir()
REV=CANDIDATE_REV;src=R/'source';CANN=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');PY='/root/ep8flow/bin/python';SDK=pathlib.Path('/root/deepep-build-validation/lueelu-roce-896f815cf26f-host79-v1/source/third-party/shmem/install/shmem')
s={'revision':REV,'native_revision':REV,'baseline_revision':'b1d6ceb198de86c17b5c174259d6de0755fe3213','experiment':'A source unchanged, upstream-built SDK runtime artifacts','root':str(R),'status':'BUILDING_CANN93','device_launch':False,'cpu_affinity':build_cpus,'nice':15,'cann_root':str(CANN),'SHMEM_ROOT':str(SDK),'reference_profile_enabled':False,'test_revision':CANDIDATE_REV}
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(phase,args,cwd=R,timeout=180):
 s['phase']=phase;save()
 with (R/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed exit '+str(p.returncode)
 return (R/(phase+'.log')).read_text(errors='replace')
clean={k:v for k,v in os.environ.items() if not k.startswith(('ASCEND_','HCCL_','GE_')) and k not in ['LD_LIBRARY_PATH','LD_PRELOAD','PYTHONPATH','PYTHONHOME']}
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null\nenv -0'],env=clean);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
env.update(DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RDMA='ON',DEEPEP_EP16_PREREADY_DIAGNOSTIC='OFF',DEEPEP_EP16_RECEIVER_DIAGNOSTIC='OFF',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='4',MAX_JOBS='4',CCACHE_DISABLE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_RUN_REVISION=REV)
save()
try:
 assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
 bundle=R/'candidate.bundle';bundle.write_bytes(BUNDLE_BYTES);assert sha(bundle)==BUNDLE_SHA
 run('clone',['git','clone','--no-hardlinks','--no-checkout',PARENT/'source',src]);run('candidate-fetch',['git','-C',src,'fetch',bundle,'HEAD']);run('checkout',['git','-C',src,'checkout','--detach',REV]);assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()==REV
 for name in ['deep_jit','fmt']:
  seed=PARENT/'source/third-party'/name;target=src/'third-party'/name;pin=subprocess.check_output(['git','-C',str(src),'ls-tree','HEAD','third-party/'+name],text=True).split()[2]
  run('clone-'+name,['git','clone','--no-hardlinks','--no-checkout',seed,target]);run('checkout-'+name,['git','-C',target,'checkout','--detach',pin])
 sdk=json.loads((SDK/'deepep-sdk.json').read_text());assert sdk['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and sdk['build']['cann_version']=='9.3.0';s['sdk_build']=sdk['build']
 assert sha(SDK/'deepep-sdk.json')==comparison['new_manifest_sha256']
 for name,digest in comparison['new_runtime_hashes'].items():assert sha(SDK/'lib'/name)==digest
 for name,digest in sdk['sha256'].items():assert sha(SDK/name)==digest
 env['SHMEM_ROOT']=str(SDK)
 for name in ['wheels','build-jit-cache','prompt-jit-cache/packages']:(R/name).mkdir(parents=True)
 env['EP_JIT_CACHE_DIR']=str(R/'build-jit-cache')
 run('native-wheel',[PY,'-m','pip','wheel','-v','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',R/'wheels','.'],cwd=src,timeout=1800)
 wheels=list((R/'wheels').glob('*.whl'));assert len(wheels)==1;wheel=wheels[0];s.update(wheel=str(wheel),wheel_sha256=sha(wheel))
 venv=R/'runtime-installed';run('private-venv',[PY,'-m','venv','--system-site-packages',venv]);py=venv/'bin/python'
 pure=pathlib.Path(subprocess.check_output([str(py),'-c','import sysconfig;print(sysconfig.get_path("purelib"))'],env=env,text=True).strip());(pure/'existing-framework-dependencies.pth').write_text('/root/ep8flow/lib/python3.11/site-packages\n')
 run('private-wheel-install',[py,'-m','pip','install','--no-index','--no-deps','--ignore-installed',wheel]);env['PYTHONPATH']=str(R);env['EP_JIT_CACHE_DIR']=str(R/'prompt-jit-cache/packages')
 probe="import runpy,pathlib,json,torch,torch_npu;h=runpy.run_path("+repr(str(src/'tests/elastic/test_dispatch.py'))+");p=h['_import_installed_deep_ep']();a=pathlib.Path(p.__file__).resolve();assert str(a).startswith("+repr(str(pure)+'/')+");assert not torch.npu.is_initialized();print(json.dumps({'python':__import__('sys').executable,'package_selected_by_test':str(a),'torch':torch.__version__,'torch_npu':torch_npu.__version__}))"
 selected=json.loads(run('cpu-installed-import',[py,'-c',probe]).splitlines()[-1]);s.update(selected)
 linkage_probe='import hashlib,json,pathlib,torch,torch_npu; from deep_ep._native import require_native; import deep_ep; n=require_native("SDK linkage audit"); root=pathlib.Path(deep_ep.__file__).parent; names=["libshmem_utils.so","aclshmem_bootstrap_config_store.so","aclshmem_bootstrap_uid.so","libshmem.so"]; info=json.loads((root/"_build_info.json").read_text()); maps={}; lines=pathlib.Path("/proc/self/maps").read_text().splitlines(); paths={pathlib.Path(x.split(maxsplit=5)[5]).resolve() for x in lines if len(x.split(maxsplit=5))==6 and x.split(maxsplit=5)[5].startswith("/")}; expected=(root/".libs").resolve(); [(maps.update({name:dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())})) for path in paths for name in names if path.name==name]; assert set(maps)==set(names); assert all(pathlib.Path(v["path"]).parent==expected and v["sha256"]==info["shmem_runtime"][k] for k,v in maps.items()); assert pathlib.Path(n.shmem_library_path()).resolve()==expected/"libshmem.so"; assert not torch.npu.is_initialized(); print(json.dumps(dict(status="CPU_NATIVE_LINKAGE_PASS",loaded_runtime=maps,npu_initialized=False)))'
 linked=json.loads(run('cpu-native-linkage',[py,'-c',linkage_probe]).splitlines()[-1]);s['cpu_linkage']=linked
 assert {name:item['sha256'] for name,item in linked['loaded_runtime'].items()}==comparison['new_runtime_hashes']
 old_source=OLD/'source';old_package=pathlib.Path(old_build['package_selected_by_test']).parent;package=pathlib.Path(selected['package_selected_by_test']).parent
 def headers(base):return {str(x.relative_to(base)):sha(x) for x in base.rglob('*') if x.is_file() and x.suffix in ['.h','.hpp','.inc']}
 old_sdk_headers={}
 for part in ['include','src']:
  base=pathlib.Path(old_build['SHMEM_ROOT'])/part
  if base.exists():old_sdk_headers.update({part+'/'+k:v for k,v in headers(base).items()})
 new_sdk_headers={}
 for part in ['include','src']:
  base=SDK/part
  if base.exists():new_sdk_headers.update({part+'/'+k:v for k,v in headers(base).items()})
 assert headers(old_package/'_kernel_src/shmem')==old_sdk_headers
 assert headers(package/'_kernel_src/shmem')==new_sdk_headers
 (R/'jit-header-proof.json').write_text(json.dumps(dict(old_sdk_headers=old_sdk_headers,new_sdk_headers=new_sdk_headers,old_wheel_headers=headers(old_package/'_kernel_src/shmem'),new_wheel_headers=headers(package/'_kernel_src/shmem')),indent=2))
 s['jit_header_difference_count']=sum(old_sdk_headers.get(k)!=new_sdk_headers.get(k) for k in set(old_sdk_headers)|set(new_sdk_headers));s['jit_headers_match_selected_sdk']=True
 def flags(source,sdkroot,runroot):
  result={}
  for path in (source/'build').rglob('flags.make'):
   target='/'.join(path.parts[path.parts.index('CMakeFiles')+1:]) if 'CMakeFiles' in path.parts else str(path.relative_to(source))
   for line in path.read_text(errors='replace').splitlines():
    if line.startswith(('CXX_FLAGS','CXX_DEFINES','CXX_INCLUDES','C_FLAGS','C_DEFINES','C_INCLUDES')):
     normalized=line.replace(str(sdkroot),'SDK_ROOT').replace(str(source),'SOURCE_ROOT').replace(str(runroot),'RUN_ROOT')
     result[target+':'+line.split('=',1)[0].strip()]=normalized
  return result
 old_flags=flags(old_source,pathlib.Path(old_build['SHMEM_ROOT']),OLD);new_flags=flags(src,SDK,R)
 (R/'native-compile-flags.json').write_text(json.dumps(dict(old=old_flags,new=new_flags),indent=2))
 s['old_native_compile_flag_entries']=len(old_flags);s['new_native_compile_flag_entries']=len(new_flags);s['native_compile_flag_differences']=[k for k in sorted(set(old_flags)|set(new_flags)) if old_flags.get(k)!=new_flags.get(k)][:16];save()

 dirty=subprocess.check_output(['git','-C',str(src),'status','--porcelain','--untracked-files=normal'],text=True);assert not subprocess.check_output(['git','-C',str(src),'diff','HEAD','--name-only'],text=True);s['source_dirty_after']=dirty;s['run_dirty']=bool(dirty)
 exports={k:env[k] for k in ['SHMEM_ROOT','PYTHONPATH','EP_JIT_CACHE_DIR','ASCEND_PROF_SK_ON','ASCEND_LAUNCH_BLOCKING','debug_op_exec_trace','OMP_NUM_THREADS','MKL_NUM_THREADS','DEEPEP_LL_RUN_REVISION']};exports['DEEPEP_LL_RUN_DIRTY']='1' if dirty else '0'
 (R/'environment-installed.sh').write_text('source '+shlex.quote(str(CANN/'set_env.sh'))+'\nunset DEEPEP_LL_INIT_TRACE\nulimit -Sn 65536\n'+''.join('export '+k+'='+shlex.quote(v)+'\n' for k,v in exports.items()))
 (R/'runtime-installed-result.json').write_text(json.dumps({'revision':REV,'status':'PRIVATE_INSTALLED_RUNTIME_VERIFIED_BY_TEST_SELECTOR','selected':selected,'python':str(py),'wheel_sha256':sha(wheel)},indent=2))
 old=PARENT
 for name in ['check_npu_status.py','env_list.json']:shutil.copy2(old/name,R/name)
 s.update(status='WHEEL_BUILT_INSTALLED_CPU_VERIFIED',fresh_run_JIT_cache_empty=not any((R/'prompt-jit-cache/packages').iterdir()));save()
except Exception as e:
 s.update(status='BUILD_FAILED_NO_DEVICE',error=type(e).__name__+': '+str(e)[:300]);(R/'build-error.txt').write_text(traceback.format_exc());log=R/(s.get('phase','')+'.log');s['first_errors']=[x[:300] for x in log.read_text(errors='replace').splitlines() if any(t in x.lower() for t in ['error:','fatal error','cmake error','failed'])][:5] if log.exists() else [];save()

if 'EVENT_BRIEF' in globals():
 s['event_api_evidence']=str(EVENT_ROOT/'capacity-excerpts.json');save()
source_fused_idle('post-build-idle')
s.update(pre_build_idle=True,post_build_idle=True,new_sdk_manifest_sha256=comparison['new_manifest_sha256'],old_sdk_manifest_sha256=comparison['old_manifest_sha256']);save()
brief={k:v for k,v in s.items() if k not in ['source_dirty_after']};text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<11000;print(text)

if s["status"]!="WHEEL_BUILT_INSTALLED_CPU_VERIFIED":raise SystemExit(1)
