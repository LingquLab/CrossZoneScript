"""Compile only. Never initialize ACL/NPU, import torch_npu, launch, or signal jobs."""
import hashlib,json,os,re,shlex,subprocess,sys,time
from pathlib import Path
cfg=json.loads(sys.argv[1]);root=Path(cfg['root']);src=root/'source'
state=dict(host=cfg['host'],revision=cfg['revision'],root=str(root),device_launch=False,cann=cfg['cann'],sdk=cfg.get('sdk'),checks=[])
def save(): (root/'compile-receipt.json').write_text(json.dumps(state,indent=2))
def run(name,args,timeout=900):
 log=root/(name+'.log');start=time.monotonic();save()
 with log.open('wb') as out:
  try:q=subprocess.run(args,cwd=src,stdout=out,stderr=subprocess.STDOUT,timeout=timeout);rc=q.returncode
  except subprocess.TimeoutExpired: rc=-999
 lines=log.read_text(errors='replace').splitlines()
 errors=[line.strip()[:400] for line in lines if any(t in line.lower() for t in ['error:','fatal error','cmake error','error at','not found','no such file'])]
 row=dict(check=name,exit_code=rc,seconds=round(time.monotonic()-start,1),status='PASS' if rc==0 else 'FAIL')
 if rc:row['first_errors']=(errors[:5] or [line[:300] for line in lines[-4:]])
 state['checks'].append(row);save();return rc
try:
 donor=Path(cfg['third_party']);tp=src/'third-party';tp.mkdir(exist_ok=True)
 for name in ['catlass','deep_jit','fmt','shmem']:
  dest=tp/name
  if dest.exists() and not any(dest.iterdir()):dest.rmdir()
  if not dest.exists() and (donor/name).is_dir():dest.symlink_to(donor/name,target_is_directory=True)
 cann=Path(cfg['cann']);sdk=Path(cfg['sdk']) if cfg.get('sdk') else None
 identity={}
 if sdk and (sdk/'deepep-sdk.json').is_file():identity=json.loads((sdk/'deepep-sdk.json').read_text())
 state['sdk_identity_present']=bool(identity)
 state['sdk_build']=identity.get('build',{})
 if cfg.get('sdk_copy_source_host'):state['sdk_copy_source_host']=cfg['sdk_copy_source_host']
 if sdk and (sdk/'lib/libshmem.so').is_file():state['sdk_lib_sha256']=hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()
 build=identity.get('build',{});mode=build.get('hns_1825_pi_on_chip')
 modes=[mode] if mode in (0,1) else [0,1]
 state['pi_modes']=modes;state['pi_identity_verified']=mode in (0,1)
 shmem=sdk if sdk and (sdk/'src/device').is_dir() else tp/'shmem'
 state['device_shmem_headers']=str(shmem)
 includes=[src/'deep_ep/include',src/'csrc',shmem/'include',shmem/'src',shmem/'src/device',shmem/'src/device_simt',cann/'include',cann/'aarch64-linux/include',cann/'x86_64-linux/include',cann/'compiler/tikcpp',cann/'compiler/tikcpp/tikcfw',cann/'compiler/tikcpp/tikcfw/impl',cann/'compiler/tikcpp/tikcfw/interface']
 for p in [cann/'include/runtime',cann/'include/experiment/runtime',cann/'pkg_inc/runtime']:
  if p.is_dir():includes.append(p)
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\nexport ASCEND_HOME_PATH='+shlex.quote(str(cann))+'\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexport CMAKE_BUILD_PARALLEL_LEVEL=2\n'
 if sdk:prefix+='export SHMEM_ROOT='+shlex.quote(str(sdk))+'\n'
 def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(a) for a in args])]
 for header in ['csrc/kernels/ep/ep16_wave.hpp','csrc/kernels/ep/inspect_ep16_wave.hpp']:
  snippets=re.findall(r'R"\((.*?)\)"',(src/header).read_text(),re.S)
  assert len(snippets)==(2 if header.endswith('/ep16_wave.hpp') else 1)
  for index,code in enumerate(snippets):
   name=Path(header).stem+'_'+str(index);unit=root/(name+'.asc');unit.write_text(code)
   for pi in modes:
    args=[cann/'bin/bisheng','-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',unit,'-o',root/(name+'-pi'+str(pi)+'.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP='+str(pi)]
    args+=['-I'+str(p) for p in includes if p.is_dir()]
    run(name+'-pi'+str(pi),shell(args),300)
 if not sdk:
  # Bounded additional search for an installed identified SDK; no library copying.
  manifest=[]
  for base in [Path('/root/deepep-build-validation'),Path('/usr/local/Ascend')]:
   q=subprocess.run(['find',str(base),'-maxdepth','6','-type','f','-name','deepep-sdk.json'],capture_output=True,text=True,timeout=45)
   manifest+=q.stdout.splitlines()[:12]
  state['additional_sdk_manifests']=manifest[:12]
  state['checks'].append(dict(check='native',status='BLOCKED',reason='No installed identified SHMEM SDK selected; system SDK untouched'))
 else:
  py=cfg['python']
  query=subprocess.run([py,'-m','pybind11','--cmakedir'],capture_output=True,text=True,timeout=30)
  assert query.returncode==0
  args=['cmake','-S',src,'-B',root/'native-build','-DPython_EXECUTABLE='+py,'-Dpybind11_DIR='+query.stdout.strip(),'-DASCEND_HOME_PATH='+str(cann),'-DSHMEM_ROOT='+str(sdk),'-DDEEPEP_NPU_ARCH=Ascend950','-DCMAKE_BUILD_TYPE=Release']
  if run('native-configure',shell(args),180)==0:
   run('native-build',shell(['cmake','--build',root/'native-build','--target','_C','--parallel','2']),1000)
 state['status']='PASS' if all(x['status']=='PASS' for x in state['checks']) else 'INCOMPLETE'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();print(json.dumps(state,separators=(',',':')))
sys.exit(0 if state['status']=='PASS' else 1)
