"""有界启动目标 shell 容器并采集明确标记的环境 JSON。"""
import json
from pathlib import Path
import shlex
import subprocess


def call(argv, timeout=20):
    return subprocess.run(argv, capture_output=True, timeout=timeout)


result = dict(host=HOST, status='failed', container=CONTAINER, container_started=False, npu_workloads_started=False)
try:
    p = call(['docker', 'inspect', CONTAINER])
    assert p.returncode == 0, 'container_inspect_failed'
    info = json.loads(p.stdout)[0]
    if not info['State']['Running']:
        command = info['Config'].get('Cmd') or []
        entrypoint = info['Config'].get('Entrypoint') or []
        allowed = command in (['bash'], ['/bin/bash'], ['sh'], ['/bin/sh'], ['sleep', 'infinity'], ['tail', '-f', '/dev/null'])
        assert allowed and not entrypoint, 'stopped_container_has_nontrivial_startup_command'
        started = call(['docker', 'start', CONTAINER], 30)
        assert started.returncode == 0, 'container_start_failed'
        result['container_started'] = True
    inner = r'''import importlib.metadata, json, os, platform, shutil, sys
from pathlib import Path
packages = {}
for name in ('torch', 'torch-npu', 'tilelang', 'numpy', 'ninja', 'tree-sitter', 'tree-sitter-cpp'):
    try: packages[name] = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError: packages[name] = None
out = dict(python=sys.executable, python_version=platform.python_version(), architecture=platform.machine(), packages=packages,
    cann_root=os.environ.get('ASCEND_HOME_PATH') or os.environ.get('ASCEND_TOOLKIT_HOME'),
    deployed_wrapper_exists=Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file(),
    tools={n: shutil.which(n) for n in ('git', 'ssh', 'scp', 'npu-smi', 'timeout', 'c++')})
try:
    import torch, torch_npu
    out['runtime_import_ok'] = True
    out['runtime_versions'] = dict(torch=torch.__version__, torch_npu=torch_npu.__version__)
except Exception as exc:
    out['runtime_import_ok'] = False
    out['runtime_error_type'] = type(exc).__name__
print('PR22_ENV_JSON=' + json.dumps(out), flush=True)
'''
    for mode in ('direct', 'clean_shell', 'login_shell'):
        base = ['timeout', '25', 'docker', 'exec', CONTAINER]
        if mode == 'direct':
            argv = base + ['python3', '-B', '-c', inner]
        elif mode == 'clean_shell':
            command = 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; python3 -B -c ' + shlex.quote(inner)
            argv = base + ['bash', '--noprofile', '--norc', '-c', command]
        else:
            argv = base + ['bash', '-lc', 'python3 -B -c ' + shlex.quote(inner)]
        p = call(argv, 30)
        entry = dict(exit_code=p.returncode, stdout_bytes=len(p.stdout), stderr_bytes=len(p.stderr))
        lines = [line for line in p.stdout.decode('utf-8', errors='replace').splitlines() if line.startswith('PR22_ENV_JSON=')]
        if lines:
            entry['environment'] = json.loads(lines[-1].split('=', 1)[1])
        result[mode] = entry
    result['status'] = 'passed' if any(result[m].get('environment') for m in ('direct', 'clean_shell', 'login_shell')) else 'failed'
except Exception as exc:
    result['error_type'] = type(exc).__name__
    result['reason'] = str(exc)[:160] if isinstance(exc, AssertionError) else 'environment_probe_failed'
print(json.dumps(result))
