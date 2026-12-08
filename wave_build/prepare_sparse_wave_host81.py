"""Rebuild only Wave with the identified private SDK, then test BS128 Direct."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import hashlib,json,os,shlex,shutil,subprocess,sys,time
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host81-bs128-v1')
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
assert not root.exists(), 'Private Wave attempt exists; inspect saved evidence without replay'
root.mkdir();receipt=root/'prepare-receipt.json'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
state=dict(status='PREPARING',root=str(root),host='90.90.93.81',bs=128,device_launch=False,checks=[])
def save():receipt.write_text(json.dumps(state,indent=2))
def run(label,args,cwd=None,timeout=1500):
 state['phase']=label;save();start=time.monotonic()
 with (root/(label+'.log')).open('wb') as out:q=subprocess.run(args,cwd=cwd,stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
 row=dict(phase=label,exit_code=q.returncode,seconds=round(time.monotonic()-start,1));state['checks'].append(row)
 if q.returncode:
  lines=(root/(label+'.log')).read_text(errors='replace').splitlines()
  row['first_errors']=[s[:350] for s in lines if any(t in s.lower() for t in ['error:','error at','runtimeerror:','not found','no such file'])][:6]
  raise RuntimeError(label+' failed')
 save()
try:
 sdk_receipt=json.loads(Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1/receipt.json').read_text())
 assert sdk_receipt['status']=='PASS' and sdk_receipt['sparse_api_exported']
 sdk=Path(sdk_receipt['sdk']);state['sdk']=str(sdk);state['sdk_build']=sdk_receipt['sdk_build']
 source=root/'wave-source'
 shutil.copytree(old/'wave-source',source,symlinks=True,ignore=shutil.ignore_patterns('.git','build','dist','*.egg-info','__pycache__'))
 cfg=json.loads((old/'config.json').read_text());cfg.update(root=str(root),sdk=str(sdk))
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 py=cfg['python'];runtime=root/'wave-runtime';wheels=root/'wave-wheels';wheels.mkdir()
 prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
 values=dict(ASCEND_HOME_PATH=cfg['cann'],SHMEM_ROOT=str(sdk),DEEPEP_NPU_ARCH='Ascend950',TORCH_DEVICE_BACKEND_AUTOLOAD='0',CMAKE_BUILD_PARALLEL_LEVEL='2',MAX_JOBS='2',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
 for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
 def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
 run('wave-wheel',shell([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',wheels,'.']),source)
 found=list(wheels.glob('*.whl'));assert len(found)==1
 run('wave-venv',[py,'-m','venv','--system-site-packages',str(runtime)],timeout=60)
 rp=runtime/'bin/python'
 # Match the existing, qualified base Python dependencies without replacing them.
 sites=json.loads(subprocess.check_output([py,'-c','import site,json;print(json.dumps(site.getsitepackages()))'],text=True))
 site=Path(subprocess.check_output([str(rp),'-c','import sysconfig;print(sysconfig.get_path("purelib"))'],text=True).strip())
 (site/'donor-dependencies.pth').write_text('\n'.join(sites)+'\n')
 run('wave-install',shell([rp,'-m','pip','install','--no-index','--no-deps','--ignore-installed',found[0]]),timeout=120)
 probe='import torch,torch_npu,deep_ep,sysconfig,ctypes;from pathlib import Path; package=Path(deep_ep.__file__).resolve().parent;assert package==Path(sysconfig.get_path("purelib"))/"deep_ep";lib=ctypes.CDLL(str(package/".libs/libshmem.so"));assert hasattr(lib,"aclshmemx_set_udma_peer_qp_masks");from deep_ep._native import require_native;n=require_native("sparse sdk");assert hasattr(n,"prepare_ep16_wave");assert not torch.npu.is_initialized();print("CPU_IMPORT_AND_SPARSE_EXPORT_PASS")'
 run('wave-cpu-import',shell([rp,'-c',probe]),root,timeout=90)
 state['runtimes']=dict(prior['runtimes']);state['runtimes']['wave']=dict(python=str(rp),source=str(source),revision=cfg['wave_revision'],wheel_sha256=hashlib.sha256(found[0].read_bytes()).hexdigest(),sdk_lib_sha256=sdk_receipt['sdk_lib_sha256'])
 state.update(status='PREPARED',harness=prior['harness'],harness_revision=prior['harness_revision'])
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();print(json.dumps(state,separators=(',',':')))
sys.exit(0 if state['status']=='PREPARED' else 1)
'''
ssh=find_ssh('90.90.93.81')
q=subprocess.run([*ssh,'python3 -'],input=PREP,capture_output=True,text=True,timeout=1800)
Path('sparse-wave-prepare.stdout.log').write_text(q.stdout);Path('sparse-wave-prepare.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Sparse Wave runtime preparation failed; inspect private saved receipt without replay'
prepared=json.loads(q.stdout);assert prepared['status']=='PREPARED'
code='VERSIONS=["direct"]\nROOT='+repr('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('sparse-wave-direct.stdout.log').write_text(q.stdout);Path('sparse-wave-direct.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Sparse Wave Direct incomplete; inspect private saved benchmark receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
