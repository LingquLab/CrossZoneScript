"""Resume only the failed wheel stage with an isolated pinned pybind11 overlay."""
import contextlib
import io
import json
from pathlib import Path
from profile_common import ROOT, SRC, PY, build_env
from remote_build_combine_host81 import BASE_PY, run_logged

old=json.loads((ROOT/'build-result.json').read_text())
assert old['status']=='BUILD_FAILED' and 'pybind11 version differs' in old.get('error',''), 'Resume only the diagnosed pybind11 failure'
(ROOT/'build-result.initial-failed.json').write_text(json.dumps(old,indent=2))
env=build_env()
env.update(DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',TORCH_DEVICE_BACKEND_AUTOLOAD='0',MAX_JOBS='8',CMAKE_BUILD_PARALLEL_LEVEL='8',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
state=dict(status='RESUMING',root=str(ROOT),cann='/usr/local/Ascend/cann-9.2.T101',timings={})
try:
    build_env_root=ROOT/'build-env'
    assert not build_env_root.exists(),'New build overlay already exists; inspect before retry'
    run_logged('build-overlay-venv',[BASE_PY,'-m','venv','--system-site-packages',build_env_root],env=env,timeout=120)
    build_py=build_env_root/'bin/python'
    wheels=list((ROOT/'build-deps').glob('pybind11-3.0.4-*.whl'))
    assert len(wheels)==1
    run_logged('build-overlay-pybind',[build_py,'-m','pip','install','--no-index','--no-deps','--ignore-installed',wheels[0]],env=env,timeout=60)
    run_logged('build-overlay-check',[build_py,'-c',"import pybind11;assert pybind11.__version__=='3.0.4';print(pybind11.__version__)"],env=env,timeout=15)
    state['timings']['wheel_s']=run_logged('wheel-resume',[build_py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',ROOT/'wheels','.'],cwd=SRC,env=env,timeout=1200)
    candidates=sorted((ROOT/'wheels').glob('*.whl'));assert len(candidates)==1
    wheel=candidates[0]
    import hashlib
    state['wheel_sha256']=hashlib.sha256(wheel.read_bytes()).hexdigest()
    assert not (ROOT/'runtime').exists(),'Runtime exists unexpectedly; inspect before install'
    run_logged('runtime-venv-resume',[BASE_PY,'-m','venv','--system-site-packages',ROOT/'runtime'],env=env,timeout=120)
    run_logged('install-resume',[PY,'-m','pip','install','--no-index','--no-deps','--ignore-installed',wheel],env=env,timeout=120)
    run_logged('cpu-import-resume',[PY,'-c',"import torch,torch_npu,deep_ep;from deep_ep._native import require_native;n=require_native('cpu-check');assert hasattr(n,'combine_ep16_ubx');assert not torch.npu.is_initialized();print('CPU_IMPORT_OK')"],cwd=ROOT,env=env,timeout=60)
    state['status']='BUILD_AND_CPU_IMPORT_PASS'
except Exception as exc:state.update(status='BUILD_FAILED',error=str(exc)[-1000:])
(ROOT/'build-result.json').write_text(json.dumps(state,indent=2))
print(json.dumps(state,ensure_ascii=True,separators=(',',':')))
