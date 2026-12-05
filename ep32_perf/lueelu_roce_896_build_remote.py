import pathlib,json,subprocess,os,shlex,shutil,hashlib,traceback
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;build_cpus=affinity[-4:];os.sched_setaffinity(0,build_cpus);os.nice(15)
R=pathlib.Path('/root/deepep-build-validation/lueelu-roce-'+CANDIDATE_REV[:12]+'-host79-v1');PARENT=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1');assert not R.exists(),'Inspect prior state before replay';R.mkdir()
REV=CANDIDATE_REV;src=R/'source';CANN=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');PY='/root/ep8flow/bin/python';SDK=src/'third-party/shmem/install/shmem'
s={'revision':REV,'native_revision':REV,'source_upstream':'https://github.com/lueelu/DeepEP.git','test_revision':None,'same_input_test_pending':True,'root':str(R),'status':'BUILDING_CANN93','device_launch':False,'cpu_affinity':build_cpus,'nice':15,'cann_root':str(CANN),'SHMEM_ROOT':str(SDK)}
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(phase,args,cwd=R,timeout=180):
 s['phase']=phase;save()
 with (R/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed exit '+str(p.returncode)
 return (R/(phase+'.log')).read_text(errors='replace')
clean={k:v for k,v in os.environ.items() if not k.startswith(('ASCEND_','HCCL_','GE_')) and k not in ['LD_LIBRARY_PATH','LD_PRELOAD','PYTHONPATH','PYTHONHOME']}
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null\nenv -0'],env=clean);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
env.update(DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RDMA='ON',DEEPEP_HNS_1825_PI_ON_CHIP='1',DEEPEP_EP16_PREREADY_DIAGNOSTIC='OFF',DEEPEP_EP16_RECEIVER_DIAGNOSTIC='OFF',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='4',MAX_JOBS='4',CCACHE_DISABLE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_RUN_REVISION=REV)
save()
try:
 assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
 bundle=R/'candidate.bundle';bundle.write_bytes(BUNDLE_BYTES);assert sha(bundle)==BUNDLE_SHA
 run('clone',['git','clone','--no-hardlinks','--no-checkout',PARENT/'source',src]);run('candidate-fetch',['git','-C',src,'fetch',bundle,'HEAD']);run('checkout',['git','-C',src,'checkout','--detach',REV]);assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()==REV
 for name in ['deep_jit','fmt','shmem']:
  seed=PARENT/'source/third-party'/name;target=src/'third-party'/name;pin=subprocess.check_output(['git','-C',str(src),'ls-tree','HEAD','third-party/'+name],text=True).split()[2]
  run('clone-'+name,['git','clone','--no-hardlinks','--no-checkout',seed,target]);run('checkout-'+name,['git','-C',target,'checkout','--detach',pin])
 pins={name:subprocess.check_output(['git','-C',str(src),'ls-tree','HEAD','third-party/'+name],text=True).split()[2] for name in ['shmem','deep_jit','fmt','catlass']}
 assert pins=={'shmem':'b41a8fa560b03ddfd9001052cd6002c6a28de809','deep_jit':'65f513952b8771408a19202f65e36398522db6db','fmt':'40626af88bd7df9a5fb80be7b25ac85b122d6c21','catlass':'2b4bd7cbf7e67ebab23d7d5a99d472c83f90d9a1'}
 lock=json.loads((src/'dependencies.lock.json').read_text());assert lock['shmem']['revision']==pins['shmem'] and lock['megamoe']['catlass_revision']==pins['catlass']
 s.update(declared_gitlinks=pins,optional_catlass_used=False,private_sdk_build=True);save()
 json_seed=PARENT/'source/third-party/shmem/3rdparty/json';json_target=src/'third-party/shmem/3rdparty/json'
 assert (json_seed/'single_include/nlohmann/json.hpp').is_file()
 shutil.copytree(json_seed,json_target,ignore=shutil.ignore_patterns('.git','build','_build','install'))
 assert sha(json_seed/'single_include/nlohmann/json.hpp')==sha(json_target/'single_include/nlohmann/json.hpp')
 s['json_header_sha256']=sha(json_target/'single_include/nlohmann/json.hpp');save()
 env.pop('SHMEM_ROOT',None)
 run('private-shmem-cann93',[PY,'scripts/build_shmem.py','--rdma-backend','HNS_1825'],cwd=src,timeout=1800)
 sdk=json.loads((SDK/'deepep-sdk.json').read_text());assert sdk['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and sdk['build']['cann_version']=='9.3.0';s['sdk_build']=sdk['build']
 assert set(sdk['build'])=={'cann_version','cann_timestamp','target','source_patches','rdma_backend','hns_1825_pi_on_chip'}
 assert sdk['build']['target']=='Ascend950' and sdk['build']['source_patches']==[] and sdk['build']['rdma_backend']=='HNS_1825' and sdk['build']['hns_1825_pi_on_chip']==1
 s['sdk_manifest_sha256']=sha(SDK/'deepep-sdk.json');save()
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
s.update(pre_build_idle=True,post_build_idle=True,no_dispatch=True);save()
brief={k:v for k,v in s.items() if k not in ['source_dirty_after','declared_gitlinks']};text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3600;print(text)

if s["status"]!="WHEEL_BUILT_INSTALLED_CPU_VERIFIED":raise SystemExit(1)
