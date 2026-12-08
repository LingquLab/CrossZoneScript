"""Build the matched Wave ABI-v2 native wheel and CANN kernels; never launch NPU."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host81-bs128-v1')
root=Path('/root/deepep-build-validation/ep16-wave-p0-82be525-host81-v1')
assert not root.exists(),'ABI-v2 build exists; inspect saved receipt without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
root.mkdir();receipt=root/'prepare-receipt.json'
state=dict(status='BUILDING',root=str(root),host='90.90.93.81',revision=OVERLAY['revision'],plan_abi=2,device_launch=False,checks=[])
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
 cfg=json.loads((old/'config.json').read_text());cann=Path(cfg['cann']);sdk=Path(prior['sdk']);py=cfg['python']
 assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
 source=root/'wave-source'
 shutil.copytree(Path(prior['runtimes']['wave']['source']),source,symlinks=True,ignore=shutil.ignore_patterns('.git','build','dist','*.egg-info','__pycache__'))
 state['overlay_sha256']={}
 for path,text in OVERLAY['files'].items():
  target=source/path;assert target.is_file();target.write_text(text)
  state['overlay_sha256'][path]=hashlib.sha256(target.read_bytes()).hexdigest()
 state.update(sdk=str(sdk),sdk_build=prior.get('sdk_build'),cann=str(cann),source_base_revision=prior['runtimes']['wave']['revision'])
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
 values=dict(ASCEND_HOME_PATH=str(cann),SHMEM_ROOT=str(sdk),DEEPEP_NPU_ARCH='Ascend950',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='2',MAX_JOBS='2',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
 for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
 def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
 inc=[source/'deep_ep/include',source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
 inc += [cann/p for p in ['include','aarch64-linux/include','x86_64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
 units=re.findall(r'R"\((.*?)\)"',(source/'csrc/kernels/ep/ep16_wave.hpp').read_text(),re.S);assert len(units)==2
 for index,code in enumerate(units):
  unit=root/('kernel-'+str(index)+'.asc');unit.write_text(code)
  args=[cann/'bin/bisheng','-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',unit,'-o',root/('kernel-'+str(index)+'.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP=1']
  args+=['-I'+str(p) for p in inc if p.is_dir()]
  run('cann-kernel-'+str(index),shell(args),source,timeout=300)
 wheels=root/'wheels';wheels.mkdir()
 run('native-wheel',shell([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',wheels,'.']),source)
 found=list(wheels.glob('*.whl'));assert len(found)==1
 runtime=root/'wave-runtime';run('runtime-create',[py,'-m','venv','--system-site-packages',runtime],timeout=60)
 rp=runtime/'bin/python'
 sites=json.loads(subprocess.check_output([py,'-c','import site,json;print(json.dumps(site.getsitepackages()))'],text=True))
 site=Path(subprocess.check_output([str(rp),'-c','import sysconfig;print(sysconfig.get_path("purelib"))'],text=True).strip())
 (site/'donor-dependencies.pth').write_text('\n'.join(sites)+'\n')
 run('runtime-install',shell([rp,'-m','pip','install','--no-index','--no-deps','--ignore-installed',found[0]]),timeout=120)
 probe='import torch,torch_npu,deep_ep,sysconfig;from pathlib import Path;from deep_ep import ep16_wave_plan;from deep_ep._native import require_native;assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";assert ep16_wave_plan._ABI==2;assert hasattr(require_native("ABI-v2 build"),"prepare_ep16_wave");assert not torch.npu.is_initialized();print("ABI2_CPU_IMPORT_PASS")'
 run('cpu-import',shell([rp,'-c',probe]),root,timeout=90)
 # Ready for a separate, explicitly idle-admitted device test. No NPU touched.
 config=dict(cfg,root=str(root),bs=128,wave_revision=OVERLAY['revision']);(root/'config.json').write_text(json.dumps(config,indent=2))
 state['runtimes']=dict(prior['runtimes']);state['runtimes']['wave']=dict(python=str(rp),source=str(source),revision=OVERLAY['revision'],wheel_sha256=hashlib.sha256(found[0].read_bytes()).hexdigest(),sdk_lib_sha256=hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest())
 state.update(status='PREPARED',harness=prior['harness'],harness_revision=prior['harness_revision'])
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();print(json.dumps(state,separators=(',',':')))
raise SystemExit(0 if state['status']=='PREPARED' else 1)
'''
code='OVERLAY='+repr(json.loads((HERE/'p0-source-overlay.json').read_text()))+'\n'+PREP
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('p0-prepare.stdout.log').write_text(q.stdout);Path('p0-prepare.stderr.log').write_text(q.stderr)
assert q.returncode==0,'P0 build incomplete; inspect saved receipt without replay'
assert len(q.stdout.encode())<24000
print(q.stdout.strip())
