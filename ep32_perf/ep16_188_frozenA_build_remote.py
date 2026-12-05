import pathlib,json,subprocess,os,re,concurrent.futures,hashlib
PRE=pathlib.Path('/root/deepep-build-validation')/('ep16-'+CANDIDATE_REV[:12]+'-preflight-host188-frozenA-v1');assert not PRE.exists(),'Existing preflight; inspect before replay';PRE.mkdir()
SDK_CHECK=pathlib.Path('/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem')
assert hashlib.sha256((SDK_CHECK/'deepep-sdk.json').read_bytes()).hexdigest()=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
def idle188(label):
 def one(i):
  out={}
  for kind in ['proc-mem','health']:
   p=subprocess.run(['npu-smi','info','-t',kind,'-i',str(i)],capture_output=True,text=True,timeout=15);out[kind]=dict(exit=p.returncode,stdout=p.stdout,stderr=p.stderr)
  return dict(board=i,**out)
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(16)))
 (PRE/(label+'.json')).write_text(json.dumps(rows,indent=2))
 assert all(x['proc-mem']['exit']==0 and re.search(r'NPU ID\s*:',x['proc-mem']['stdout']) and not re.search(r'Process id\s*:\s*\d+|error|fail|invalid',x['proc-mem']['stdout']+x['proc-mem']['stderr'],re.I) and x['health']['exit']==0 and re.search(r'Health Status\s*:\s*OK',x['health']['stdout']) for x in rows),'Host188 busy/unknown/unhealthy'
conflicts=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  argv=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(argv).decode(errors='replace');exe=pathlib.Path(argv[0].decode(errors='replace')).name if argv else ''
  if exe in ['bisheng','ccec','ninja','cmake','make'] or ('test_ep_low_latency.py' in cmd) or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel'])):conflicts.append(int(proc.name))
 except OSError:pass
assert not conflicts,'Concurrent host188 workload/build present: '+str(conflicts)
idle188('pre-build-idle')

import pathlib,json,subprocess,os,shlex,shutil,hashlib,traceback
affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;build_cpus=affinity[-4:];os.sched_setaffinity(0,build_cpus);os.nice(15)
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+CANDIDATE_REV[:12]+'-host188-frozenA-v1');PARENT=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-cann93-v1');assert not R.exists(),'Inspect prior state before replay';R.mkdir()
REV=CANDIDATE_REV;src=R/'source';CANN=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');PY='/root/ep8flow/bin/python';SDK=pathlib.Path('/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem')
s={'revision':REV,'native_revision':REV,'baseline_revision':'5393d0d6fb832bf8a6d0f5b67b925baeb809610c','root':str(R),'status':'BUILDING_CANN93','device_launch':False,'cpu_affinity':build_cpus,'nice':15,'cann_root':str(CANN),'SHMEM_ROOT':str(SDK)}
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(phase,args,cwd=R,timeout=180):
 s['phase']=phase;save()
 with (R/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed exit '+str(p.returncode)
 return (R/(phase+'.log')).read_text(errors='replace')
clean={k:v for k,v in os.environ.items() if not k.startswith(('ASCEND_','HCCL_','GE_')) and k not in ['LD_LIBRARY_PATH','LD_PRELOAD','PYTHONPATH','PYTHONHOME']}
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null\nenv -0'],env=clean);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
env.update(DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RDMA='ON',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='4',MAX_JOBS='4',CCACHE_DISABLE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_RUN_REVISION=REV)
save()
try:
 assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
 bundle=R/'candidate.bundle';bundle.write_bytes(BUNDLE_BYTES);assert sha(bundle)==BUNDLE_SHA
 run('clone',['git','clone','--no-hardlinks','--no-checkout',PARENT/'source',src]);run('candidate-fetch',['git','-C',src,'fetch',bundle,'HEAD']);run('checkout',['git','-C',src,'checkout','--detach',REV]);assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()==REV
 for name in ['deep_jit','fmt']:
  seed=PARENT/'source/third-party'/name;target=src/'third-party'/name;pin=subprocess.check_output(['git','-C',str(src),'ls-tree','HEAD','third-party/'+name],text=True).split()[2]
  run('clone-'+name,['git','clone','--no-hardlinks','--no-checkout',seed,target]);run('checkout-'+name,['git','-C',target,'checkout','--detach',pin])
 sdk=json.loads((SDK/'deepep-sdk.json').read_text());assert sdk['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and sdk['build']['cann_version']=='9.3.0';s['sdk_build']=sdk['build']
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
 (R/'check_npu_status.py').write_bytes(CHECKER_BYTES)
 (R/'env_list.json').write_text(json.dumps({'version':1,'defaults':{'devices':list(range(16)),'probe_timeout_seconds':15},'environments':[{'name':'host188-mapped-boards','ssh':'local'}]}))
 s.update(status='WHEEL_BUILT_INSTALLED_CPU_VERIFIED',fresh_run_JIT_cache_empty=not any((R/'prompt-jit-cache/packages').iterdir()));save()
except Exception as e:
 s.update(status='BUILD_FAILED_NO_DEVICE',error=type(e).__name__+': '+str(e)[:300]);(R/'build-error.txt').write_text(traceback.format_exc());log=R/(s.get('phase','')+'.log');s['first_errors']=[x[:300] for x in log.read_text(errors='replace').splitlines() if any(t in x.lower() for t in ['error:','fatal error','cmake error','failed'])][:5] if log.exists() else [];save()

if 'EVENT_BRIEF' in globals():
 s['event_api_evidence']=str(EVENT_ROOT/'capacity-excerpts.json');save()
brief={k:v for k,v in s.items() if k not in ['source_dirty_after']};text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3600;print(text)


assert s['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED'
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()==SOURCE_PARENT
manifest_sha=sha(SDK/'deepep-sdk.json');assert manifest_sha=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
libs={k:sha(SDK/'lib'/k) for k in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']}
assert libs==FROZEN_LIBS
installed=pathlib.Path(s['package_selected_by_test']).parent;assert {k:sha(installed/'.libs'/k) for k in libs}==libs
headers=lambda root:{str(x.relative_to(root)):sha(x) for x in root.rglob('*') if x.is_file() and x.suffix in ['.h','.hpp','.inc']}
sdk_headers={}
for part in ['include','src']:
 root=SDK/part
 if root.exists():sdk_headers.update({part+'/'+k:v for k,v in headers(root).items()})
assert sdk_headers and headers(installed/'_kernel_src/shmem')==sdk_headers
idle188('post-build-idle')
s.update(host='90.90.93.188',original_A_sdk_verified=True,sdk_manifest_sha256=manifest_sha,installed_runtime_matches_A=True,jit_sdk_headers_match_A=True,source_parent=SOURCE_PARENT,production_parent='3bcc45d9a1601d7e46a472120f4a5128f084d2b8',pre_build_idle=True,post_build_idle=True,reference_profile_enabled=False)
save();print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))
