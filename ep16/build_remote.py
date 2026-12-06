"""Isolated CPU build only; never initializes NPU devices or modifies an SDK."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

REVISION = '79daabf033849b4ca06510b3cda36d8f2ccd51ec'
root = Path('/root/deepep-build-validation/ep16-combine-79daabf-b563-v1')
assert not root.exists(), 'Task root already exists; inspect receipt instead of replaying build'
root.mkdir()
state = {'revision': REVISION, 'host': '90.90.93.81', 'root': str(root), 'status': 'STARTED', 'device_launch': False}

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
    base_python = '/home/miniforge3/envs/tyf_py311/bin/python'
    source = root / 'source'
    git_env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    run('git-init', ['git', 'init', str(source)], 15, env=git_env)
    run('git-origin', ['git', 'remote', 'add', 'origin', 'https://github.com/qizhiliu0639/DeepEP.git'], 15, source, git_env)
    run('git-fetch', ['git', 'fetch', '--depth=1', 'origin', REVISION], 120, source, git_env)
    run('git-checkout', ['git', 'checkout', '--detach', REVISION], 30, source, git_env)
    assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() == REVISION
    run('git-dependencies', ['git', 'submodule', 'update', '--init', '--depth=1', 'third-party/deep_jit', 'third-party/fmt'], 240, source, git_env)
    state['dependency_revisions'] = {name: subprocess.check_output(['git', '-C', str(source / 'third-party' / name), 'rev-parse', 'HEAD'], text=True).strip() for name in ['deep_jit', 'fmt']}
    run('venv', [base_python, '-m', 'venv', '--system-site-packages', str(root / 'runtime')], 90)
    py = str(root / 'runtime/bin/python')
    wheels = root / 'wheels'
    wheels.mkdir()
    (root / 'jit-cache').mkdir()
    # Source only known process-local environment and override task outputs.
    import shlex
    prefix = 'set -eo pipefail\nsource ' + shlex.quote(str(env_script)) + ' >/dev/null\nexport EP_JIT_CACHE_DIR=' + shlex.quote(str(root / 'jit-cache')) + '\nexport CMAKE_BUILD_PARALLEL_LEVEL=4\nulimit -Sn 65536\n'
    def shell(stage, args, timeout, cwd=None):
        run(stage, ['bash', '-c', prefix + shlex.join(args)], timeout, cwd)
    shell('native-wheel', [py, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--no-cache-dir', '--wheel-dir', str(wheels), '.'], 900, source)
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
