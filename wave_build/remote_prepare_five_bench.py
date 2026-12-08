"""Build two isolated installed runtimes and one common UBX test harness."""
import hashlib,json,os,shlex,shutil,subprocess,sys,time
from pathlib import Path
cfg=json.loads(sys.argv[1]);root=Path(cfg['root'])
receipt=root/'prepare-receipt.json'
state=json.loads(receipt.read_text()) if receipt.is_file() else dict(host=cfg['host'],bs=cfg['bs'],root=str(root),device_launch=False,status='PREPARING',checks=[],runtimes={})
if state['status']=='PREPARED':
 print(json.dumps(state,separators=(',',':')));sys.exit(0)
if receipt.is_file() and not (root/'prepare-receipt-before-import-repair.json').exists():
 (root/'prepare-receipt-before-import-repair.json').write_text(receipt.read_text())
def completed(phase):return any(c['phase']==phase and c['exit_code']==0 for c in state['checks'])
def save():(root/'prepare-receipt.json').write_text(json.dumps(state,indent=2))
def run(name,argv,timeout=1500):
 save();log=root/(name+'.log');start=time.monotonic()
 with log.open('wb') as out:q=subprocess.run([str(x) for x in argv],stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
 row=dict(phase=name,exit_code=q.returncode,seconds=round(time.monotonic()-start,1));state['checks'].append(row)
 if q.returncode:
  lines=log.read_text(errors='replace').splitlines()
  matches=[s[:350] for s in lines if any(x in s.lower() for x in ['error:', 'error at','runtimeerror:','fatal error','not found','no such file'])]
  row['first_errors']=matches[:6] or [s[:300] for s in lines[-5:]];save();raise RuntimeError(name+' failed')
 save()
cann=Path(cfg['cann']);sdk=Path(cfg['sdk']);py=cfg['python']
prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
prefix+='export ASCEND_HOME_PATH='+shlex.quote(str(cann))+'\nexport SHMEM_ROOT='+shlex.quote(str(sdk))+'\n'
prefix+='export DEEPEP_NPU_ARCH=Ascend950\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexport CMAKE_BUILD_PARALLEL_LEVEL=2\nexport MAX_JOBS=2\nexport DEEPEP_BUILD_MEGAMOE=OFF\nexport DEEPEP_BUILD_EP_GMM_FUSED=OFF\nexport PIP_NO_INDEX=1\nexport PIP_DISABLE_PIP_VERSION_CHECK=1\n'
def shell(args,cwd=None):return ['bash','--noprofile','--norc','-c',prefix+('cd '+shlex.quote(str(cwd))+'\n' if cwd else '')+shlex.join([str(x) for x in args])]
try:
 assert sdk.is_dir() and (sdk/'deepep-sdk.json').is_file()
 state['sdk']=str(sdk);state['cann']=str(cann);state['sdk_build']=json.loads((sdk/'deepep-sdk.json').read_text())['build']
 for version in ('wave','baseline'):
  src=root/(version+'-source');state['phase']=version;save()
  donor=Path(cfg['third_party']);tp=src/'third-party';tp.mkdir(exist_ok=True)
  for name in ('deep_jit','fmt','catlass','shmem'):
   dest=tp/name
   if dest.is_dir() and not dest.is_symlink() and not any(dest.iterdir()):dest.rmdir()
   if not dest.exists() and (donor/name).is_dir():dest.symlink_to(donor/name,target_is_directory=True)
  wheels=root/(version+'-wheels');wheels.mkdir(exist_ok=True)
  if not completed(version+'-wheel'):run(version+'-wheel',shell([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',wheels,'.'],src),1500)
  found=list(wheels.glob('*.whl'));assert len(found)==1
  runtime=root/(version+'-runtime')
  if not completed(version+'-venv'):run(version+'-venv',[py,'-m','venv','--system-site-packages',runtime],120)
  rp=runtime/'bin/python'
  sites=json.loads(subprocess.check_output([py,'-c','import json,site;print(json.dumps(site.getsitepackages()))'],text=True))
  dest=Path(subprocess.check_output([rp,'-c','import site;print(site.getsitepackages()[0])'],text=True).strip())
  (dest/'donor-dependencies.pth').write_text('\n'.join(sites)+'\n')
  run(version+'-install-isolated',shell([rp,'-m','pip','install','--no-index','--no-deps','--ignore-installed',found[0]]),120)
  # Public symbol loading only; do not create Runtime, set an NPU, or allocate tensors.
  probe='import torch,torch_npu,deep_ep,sysconfig; from pathlib import Path; assert Path(deep_ep.__file__).resolve().parent == Path(sysconfig.get_path("purelib"))/"deep_ep", "Installed package resolves outside isolated runtime"; from deep_ep._native import require_native; n=require_native("benchmark preparation"); assert not torch.npu.is_initialized(); assert hasattr(n,"dispatch_low_latency"); assert hasattr(n,"combine_low_latency"); '
  if version=='wave':probe+='assert hasattr(n,"prepare_ep16_wave"); '
  probe+='print("CPU_IMPORT_PASS")'
  run(version+'-cpu-import',shell([rp,'-c',probe],root),90)
  state['runtimes'][version]=dict(python=str(rp),source=str(src),revision=cfg[version+'_revision'],wheel_sha256=hashlib.sha256(found[0].read_bytes()).hexdigest())
 # Keep baseline production files intact. Both packages use the blue-authored
 # benchmark/fixture from the wave revision, with the same reference helpers.
 harness=root/'harness';shutil.copytree(root/'wave-source/tests',harness/'tests')
 state['harness_revision']=cfg['wave_revision'];state['harness']=str(harness/'tests/ubx/test_combine.py')
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 state['status']='PREPARED'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();print(json.dumps(state,separators=(',',':')))
sys.exit(0 if state['status']=='PREPARED' else 1)
