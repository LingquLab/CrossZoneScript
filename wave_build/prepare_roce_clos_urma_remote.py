
import hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
old=Path(BUILD['old'])
root=Path(BUILD['root'])
assert not root.exists(),'Native Clos build exists; inspect saved receipt without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
root.mkdir();receipt=root/'prepare-receipt.json'
state=dict(status='BUILDING',root=str(root),host=BUILD['host'],revision=OVERLAY['revision'],baseline_source_revision=OVERLAY['baseline_revision'],device_launch=False,checks=[])
def save():receipt.write_text(json.dumps(state,indent=2))
def run(label,args,cwd=None,timeout=1500):
 state['phase']=label;save();log=root/(label+'.log');start=time.monotonic()
 with log.open('wb') as stream:q=subprocess.run([str(x) for x in args],cwd=cwd,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout)
 row=dict(phase=label,exit_code=q.returncode,seconds=round(time.monotonic()-start,2));state['checks'].append(row)
 if q.returncode:
  row['first_errors']=[s[:450] for s in log.read_text(errors='replace').splitlines() if any(x in s.lower() for x in ['error:','runtimeerror:','importerror:','oserror:','not found','no such file'])][:6]
  save();raise RuntimeError(label+' failed')
 save()
save()
try:
 cfg=json.loads((old/'config.json').read_text());cann=Path(cfg['cann']);sdk=Path(BUILD.get('sdk',prior['sdk']));py=cfg['python']
 assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
 assert prior['runtimes']['baseline']['revision']==OVERLAY['baseline_revision']
 source=root/'baseline-source'
 input_source=Path(prior['runtimes']['baseline']['source'])
 def ignore_source(directory,names):
  ignored=set(shutil.ignore_patterns('.git','build','dist','*.egg-info','__pycache__')(directory,names))
  if Path(directory).resolve()==(input_source/'deep_ep').resolve():
   generated={'.native-build','.libs','_kernel_src','_build_info.json','libdeepep_kernels.so','libdeepep_clos_kernels.so'}
   ignored.update(n for n in names if n in generated or (n.startswith(('_C.','_clos_C.')) and n.endswith('.so')))
  return ignored
 shutil.copytree(input_source,source,symlinks=True,ignore=ignore_source)
 state['overlay_sha256']={}
 for path,text in OVERLAY['files'].items():
  target=source/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text)
  state['overlay_sha256'][path]=hashlib.sha256(target.read_bytes()).hexdigest()
 state.update(sdk=str(sdk),sdk_build=json.loads((sdk/'deepep-sdk.json').read_text()).get('build',{}),cann=str(cann),source_base_revision=prior['runtimes']['baseline']['revision'])
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
 values=dict(ASCEND_HOME_PATH=str(cann),SHMEM_ROOT=str(sdk),DEEPEP_NPU_ARCH='Ascend950',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='2',MAX_JOBS='2',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1',LDFLAGS='-L'+str(cann/'lib64'))
 for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
 def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]

 inc=[source/'deep_ep/include',source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
 inc += [cann/p for p in ['include','aarch64-linux/include','x86_64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
 units=[]
 for clos in ('false','true'):
  for whole in ('false','true'):
   units.append('#include <ubx/kernels/combine_entry.h>\nextern "C" [[bisheng::core_ratio(0, 1)]] __global__ __aicore__ void native_clos_compile(GM_ADDR comm, GM_ADDR expert, GM_ADDR destination, GM_ADDR counts, GM_ADDR weights, GM_ADDR types, GM_ADDR relay, GM_ADDR mask, GM_ADDR output, GM_ADDR tiling, uint32_t rowLimit) { CombinePut<4,3584,8,384,245760,'+whole+',false,true,'+clos+'>(comm,expert,destination,counts,weights,types,relay,mask,output,tiling,rowLimit); }\nstatic void __instantiate_kernel() { (void)&native_clos_compile; }\n')
 units.append('#include <deep_ep/impls/ep/inspect_clos_urma.hpp>\nextern "C" [[bisheng::core_ratio(0, 1)]] __global__ __aicore__ void native_clos_inspect(__gm__ uint64_t* out, uint32_t rank) { deep_ep::inspect_clos_urma_body(out,rank); }\nstatic void __instantiate_kernel() { (void)&native_clos_inspect; }\n')
 for index,code in enumerate(units):
  unit=root/('kernel-'+str(index)+'.asc');unit.write_text(code)
  args=[cann/'bin/bisheng','-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-ffp-contract=off','-c',unit,'-o',root/('kernel-'+str(index)+'.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP=1']
  args+=['-I'+str(p) for p in inc if p.is_dir()]
  run('cann-kernel-'+str(index),shell(args),source,timeout=300)

 wheels=root/'wheels';wheels.mkdir()
 run('native-wheel',shell([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',wheels,'.']),source)
 found=list(wheels.glob('*.whl'));assert len(found)==1
 runtime=root/'wave-runtime';run('runtime-create',[py,'-m','venv','--system-site-packages',runtime],timeout=60)
 rp=runtime/'bin/python'
 sites=json.loads(subprocess.check_output([py,'-c','import sys,json;print(json.dumps([p for p in sys.path if p]))'],text=True))
 site=Path(subprocess.check_output([str(rp),'-c','import sysconfig;print(sysconfig.get_path("purelib"))'],text=True).strip())
 (site/'donor-dependencies.pth').write_text('\n'.join(sites)+'\n')
 pytest_pth=Path(prior['runtimes']['wave']['python']).parents[1]/'lib/python3.11/site-packages/pytest-donor-dependencies.pth'
 if pytest_pth.is_file():shutil.copy2(pytest_pth,site/pytest_pth.name)
 run('runtime-install',shell([rp,'-m','pip','install','--no-index','--no-deps','--ignore-installed',found[0]]),timeout=120)
 probe='import torch,torch_npu,pytest,deep_ep,sysconfig;from pathlib import Path;from deep_ep._native import require_native;n=require_native("baseline clock-v2");assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";assert n.low_latency_clock_alignment_version==2;assert hasattr(n,"low_latency_clos_urma_inspect");assert not torch.npu.is_initialized();print("BASELINE_CLOCK_V2_CPU_IMPORT_PASS")'
 run('cpu-import',shell([rp,'-c',probe]),root,timeout=90)
 # Ready for a separate, explicitly idle-admitted device test. No NPU touched.
 config=dict(cfg,root=str(root),bs=256,sdk=str(sdk),wave_revision=OVERLAY['revision']);(root/'config.json').write_text(json.dumps(config,indent=2))
 state['runtimes']=dict(prior['runtimes']);state['runtimes']['baseline']=dict(python=str(rp),source=str(source),revision=OVERLAY['revision'],wheel_sha256=hashlib.sha256(found[0].read_bytes()).hexdigest(),sdk_lib_sha256=hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest())
 state.update(status='PREPARED',harness=str(source/'tests/ubx/test_combine.py'),harness_revision=OVERLAY['revision'])
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if state['status']=='PREPARED' else 1)
