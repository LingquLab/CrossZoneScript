"""Isolated CPU build only; never initializes NPU devices or modifies an SDK."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

REVISION = '79daabf033849b4ca06510b3cda36d8f2ccd51ec'
root = Path('/root/deepep-build-validation/ep16-combine-79daabf-b563-v1')
state = json.loads((root / 'build-result.json').read_text())
assert state['revision'] == REVISION and state['status'] == 'FAILED'
assert state['stage'] == 'native-wheel-arch950' and not state['device_launch']
assert any('ASCEND_HOME_PATH must name an installed SDK' in line for line in state.get('failure_excerpt', []))
(root / 'build-result-arch950-failure.json').write_text(json.dumps(state, indent=2))
state.pop('failure_excerpt', None)
state.pop('error', None)
state.update(status='RESUMING', recovery='Use host81 installed CANN 9.3 and explicit Ascend950; preserve frozen A SHMEM; resume native-wheel only')

def save():
    (root / 'build-result.json').write_text(json.dumps(state, indent=2))

def run(stage, argv, timeout, cwd=None, env=None):
    state['stage'] = stage
    save()
    with (root / (stage + '.log')).open('wb') as log:
        p = subprocess.run(argv, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
    if p.returncode:
        # Keep full output local; export only a small diagnostic excerpt.
        lines = (root / (stage + '.log')).read_text(errors='replace').splitlines()
        selected = [x for x in lines if any(k in x.lower() for k in ['error:', 'fatal:', 'could not', 'not found', 'traceback'])]
        state['failure_excerpt'] = (selected[:8] or lines[-6:])
        raise RuntimeError(stage + ' exited ' + str(p.returncode))

try:
    env_script = Path('/root/deepep-build-validation/polish-host81-frozenA-env-v1/environment.sh')
    assert env_script.is_file()
    source = root / 'source'
    assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == REVISION
    assert not subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain', '--untracked-files=no'], text=True).strip()
    py = str(root / 'runtime/bin/python')
    assert Path(py).is_file()
    wheels = root / 'wheels'
    assert not list(wheels.glob('*.whl')), 'Unexpected completed wheel; inspect before any rebuild'
    # Source only known process-local environment and override task outputs.
    import shlex
    prefix = 'set -eo pipefail\nsource ' + shlex.quote(str(env_script)) + ' >/dev/null\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport EP_JIT_CACHE_DIR=' + shlex.quote(str(root / 'jit-cache')) + '\nexport DEEPEP_NPU_ARCH=Ascend950\nexport CMAKE_BUILD_PARALLEL_LEVEL=4\nulimit -Sn 65536\n'
    state['cann_root'] = '/usr/local/Ascend/cann-9.3.0'
    state['shmem_root'] = '/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk'
    def shell(stage, args, timeout, cwd=None):
        run(stage, ['bash', '-c', prefix + shlex.join(args)], timeout, cwd)
    shell('native-wheel-host81cann', [py, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-cache-dir', '--wheel-dir', str(wheels), '.'], 900, source)
    found = list(wheels.glob('*.whl'))
    assert len(found) == 1
    wheel = found[0]
    state['wheel_sha256'] = hashlib.sha256(wheel.read_bytes()).hexdigest()
    shell('runtime-install', [py, '-m', 'pip', 'install', '--no-index', '--no-deps', '--ignore-installed', str(wheel)], 90, root)
    shell('cpu-import', [py, '-c', "import torch,torch_npu,deep_ep; assert not torch.npu.is_initialized(); from deep_ep._native import require_native; n=require_native('EP16 CPU validation'); assert callable(n.combine_ep16_ubx); print('CPU_IMPORT_AND_EP16_BINDING_PASS')"], 60, root)
    state.update(status='CPU_BUILD_PASS', python=py, wheel=str(wheel), environment_script=str(env_script))
except Exception as exc:
    state.update(status='FAILED', error=type(exc).__name__ + ': ' + str(exc)[:400])
save()
print(json.dumps(state, ensure_ascii=True))
sys.exit(0 if state['status'] == 'CPU_BUILD_PASS' else 1)
