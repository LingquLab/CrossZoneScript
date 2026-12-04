import pathlib,json,sys,subprocess,os,hashlib,shlex,traceback,zipfile,shutil
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');REV='5393d0d6fb832bf8a6d0f5b67b925baeb809610c';SEED=pathlib.Path('/root/deepep-build-validation/baseline807-host81-6473-v1/source');SDK=SEED/'third-party/shmem/install/shmem';PY='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python'
assert R.exists() and (R/'build-result.json').exists()
previous=json.loads((R/'build-result.json').read_text());assert previous['revision']==REV and previous['status']=='BUILD_FAILED_NO_DEVICE' and previous['phase']=='clone' and not previous['device_launch'] and not (R/'native-wheel.log').exists() and not (R/'wheels').exists(),'Different/unknown build state; do not replay'
assert not (R/'build-preparation-first-failure.json').exists(),'Recovery already attempted; read receipt'
shutil.copy2(R/'build-result.json',R/'build-preparation-first-failure.json')
s={'revision':REV,'root':str(R),'status':'PREPARING','device_launch':False,'hardware_block':'latest all16 preflight not safe; no EP16 device launch','patch_applied':False,'operational_recovery':'Unborn defaultHEAD after bundle clone; verify parentobject instead; prior receipt preserved'}
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def run(phase,args,cwd=None,env=None,timeout=180):
 s['phase']=phase;save()
 with (R/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed with exit '+str(p.returncode)
 return (R/(phase+'.log')).read_text(errors='replace')
def git(p,*args):return subprocess.check_output(['git','-C',str(p),*args],text=True).strip()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
save()
try:
 data=BUNDLE_BYTES;assert hashlib.sha256(data).hexdigest()==BUNDLE_SHA;(R/'candidate.bundle').write_bytes(data)
 base_bundle=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1/candidate.bundle');assert base_bundle.is_file()
 src=R/'source';assert (src/'.git').exists();run('verify-parent-object',['git','-C',src,'cat-file','-e','341e617c46f8d19836f71510d49685749d02a3e3^{commit}'])
 run('candidate-local-fetch',['git','-C',src,'fetch',R/'candidate.bundle','HEAD']);assert git(src,'rev-parse','FETCH_HEAD')==REV
 run('checkout',['git','-C',src,'checkout','--detach',REV]);assert git(src,'rev-parse','HEAD')==REV
 run('record-origin',['git','-C',src,'remote','set-url','origin','https://github.com/qizhiliu0639/DeepEP.git'])
 s['source_bundle_provenance']={'base_revision':'341e617c46f8d19836f71510d49685749d02a3e3','base_bundle_sha256':sha(base_bundle),'incremental_bundle_sha256':sha(R/'candidate.bundle'),'published_revision':REV,'network_fetch':False}
 pins={name:git(src,'ls-tree','HEAD','third-party/'+name).split()[2] for name in ['shmem','catlass','deep_jit','fmt']}
 # Native base wheel uses the external SHMEM SDK. CATLASS is optional/MegaMoE-only;
 # default native build does not consume the other gitlinks. Do not clone an unrelated seed.
 s['dependency_materialization']={'external_shmem_sdk':str(SDK),'optional_catlass_used':False,'submodules_cloned':[],'declared_gitlink_pins':pins}
 assert not list(src.rglob('*.so')) and not list(src.rglob('*.o')),'Unexpected old native artifacts'
 s['source_dirty_before']=git(src,'status','--porcelain','--untracked-files=normal');assert not s['source_dirty_before']
 sdkmeta=json.loads((SDK/'deepep-sdk.json').read_text());assert sdkmeta['revision']==pins['shmem'] and sdkmeta['build']['cann_version']=='9.3.0'
 for name,digest in sdkmeta['sha256'].items():assert sha(SDK/name)==digest,'SDK modified '+name
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 for k in ['LD_PRELOAD','PYTHONPATH','RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']:env.pop(k,None)
 env.update(SHMEM_ROOT=str(SDK),DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RDMA='ON',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='4',MAX_JOBS='4',CCACHE_DISABLE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_RUN_REVISION=REV,DEEPEP_LL_RUN_DIRTY='0')
 for name in ['wheels','packages','build-jit-cache','prompt-jit-cache/packages']:(R/name).mkdir(parents=True)
 env['EP_JIT_CACHE_DIR']=str(R/'build-jit-cache')
 s.update(submodules=pins,SHMEM_ROOT=str(SDK),python=PY,launcher_sha256=sha(src/'tests/elastic/test_ep_low_latency.py'));save()
 run('native-wheel',[PY,'-m','pip','wheel','-v','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',R/'wheels','.'],cwd=src,env=env,timeout=2100)
 wheels=list((R/'wheels').glob('*.whl'));assert len(wheels)==1;wheel=wheels[0]
 run('install',[PY,'-m','pip','install','--no-index','--no-deps','--ignore-installed','--target',R/'packages',wheel],cwd=R,env=env)
 env['PYTHONPATH']=str(R/'packages')+':'+str(R);env['EP_JIT_CACHE_DIR']=str(R/'prompt-jit-cache/packages')
 probe="import json,pathlib,hashlib,torch,torch_npu,deep_ep; p=pathlib.Path(deep_ep.__file__).resolve();assert str(p).startswith("+repr(str(R/'packages')+'/')+");assert not torch.npu.is_initialized();info=json.loads((p.parent/'_build_info.json').read_text());print(json.dumps({'package':str(p),'python':__import__('sys').executable,'torch':torch.__version__,'torch_npu':torch_npu.__version__,'npu_initialized':torch.npu.is_initialized(),'build_info':info,'native_files':[{'name':x.name,'sha256':hashlib.sha256(x.read_bytes()).hexdigest()} for x in p.parent.glob('*.so')]}))"
 out=run('cpu-installed-import',[PY,'-c',probe],cwd=R,env=env,timeout=90);cpu=json.loads(out.splitlines()[-1]);(R/'installed-package-probe.json').write_text(json.dumps(cpu,indent=2))
 # Wheel/archive payload must equal this independently installed package.
 with zipfile.ZipFile(wheel) as z:
  for name in z.namelist():
   if name.startswith('deep_ep/') and not name.endswith('/'):assert hashlib.sha256(z.read(name)).hexdigest()==sha(R/'packages'/name),name
 s['source_dirty_after']=git(src,'status','--porcelain','--untracked-files=normal');s['run_dirty']=bool(s['source_dirty_after']);assert not git(src,'diff','HEAD','--name-only'),'Tracked source modified'
 exports={k:env[k] for k in ['SHMEM_ROOT','PYTHONPATH','EP_JIT_CACHE_DIR','ASCEND_PROF_SK_ON','ASCEND_LAUNCH_BLOCKING','debug_op_exec_trace','OMP_NUM_THREADS','MKL_NUM_THREADS','DEEPEP_LL_RUN_REVISION']};exports['DEEPEP_LL_RUN_DIRTY']='1' if s['run_dirty'] else '0'
 (R/'environment.sh').write_text('source /usr/local/Ascend/cann-9.3.0/set_env.sh\nunset DEEPEP_LL_INIT_TRACE\nulimit -Sn 65536\n'+''.join('export '+k+'='+shlex.quote(v)+'\n' for k,v in exports.items()))
 s.update(status='WHEEL_BUILT_INSTALLED_CPU_VERIFIED_DEVICE_BLOCKED',wheel=str(wheel),wheel_sha256=sha(wheel),installed_package=cpu['package'],python=cpu['python'],torch=cpu['torch'],torch_npu=cpu['torch_npu'],native_files=cpu['native_files'],fresh_run_JIT_cache_empty=not any((R/'prompt-jit-cache/packages').iterdir()));save()
except Exception as e:
 s.update(status='BUILD_FAILED_NO_DEVICE',error=type(e).__name__+': '+str(e)[:300]);(R/'build-error.txt').write_text(traceback.format_exc())
 log=R/(s.get('phase','')+'.log');s['first_errors']=[line[:350] for line in log.read_text(errors='replace').splitlines() if any(x in line.lower() for x in ['error:','fatal error','undefined reference','cmake error','assertionerror'])][:6] if log.exists() else [];save()
brief={k:v for k,v in s.items() if k not in ['submodules','source_dirty_before','source_dirty_after']};print(json.dumps(brief,separators=(',',':')))
if s['status']=='BUILD_FAILED_NO_DEVICE':raise SystemExit(1)
