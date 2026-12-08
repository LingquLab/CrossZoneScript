"""只读检查 Docker、约定目录、容器 ABI 和 0–7 卡占用。"""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def call(argv, timeout=15, input=None):
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout, input=input)
        return dict(exit_code=p.returncode, stdout=p.stdout, stderr=p.stderr)
    except subprocess.TimeoutExpired:
        return dict(exit_code=None, stdout=b'', stderr=b'', error='TIMEOUT')
    except OSError as exc:
        return dict(exit_code=None, stdout=b'', stderr=b'', error=type(exc).__name__)


result = dict(host=HOST, read_only=True, source_deployed=False, npu_workloads_started=False,
              user_id=os.geteuid(), host_deployment_exists=Path(ROOT).exists())
p = call(['docker', 'inspect', CONTAINER], 15)
result['inspect_exit_code'] = p['exit_code']
if p['exit_code'] == 0:
    info = json.loads(p['stdout'])[0]
    result['container'] = dict(name=CONTAINER, running=info['State']['Running'],
        image=info['Config']['Image'], network_mode=info['HostConfig']['NetworkMode'],
        ipc_mode=info['HostConfig']['IpcMode'], shm_bytes=info['HostConfig']['ShmSize'],
        mounts=[dict(source=m.get('Source'), destination=m['Destination'], type=m['Type'],
                     writable=m.get('RW')) for m in info.get('Mounts', [])])
    if info['State']['Running']:
        inner = r'''import importlib.metadata, json, os, platform, shutil, sys
from pathlib import Path
p = Path(ROOT)
packages = {}
for name in ('torch', 'torch-npu', 'tilelang', 'numpy', 'ninja', 'tree-sitter', 'tree-sitter-cpp'):
    try: packages[name] = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError: packages[name] = None
out = dict(python=sys.executable, python_version=platform.python_version(), architecture=platform.machine(),
    packages=packages, deployment_exists=p.exists(), cann_root=os.environ.get('ASCEND_HOME_PATH') or os.environ.get('ASCEND_TOOLKIT_HOME'),
    deployed_wrapper_exists=Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file(),
    tools={name: shutil.which(name) for name in ('git', 'ssh', 'scp', 'npu-smi', 'timeout', 'c++')})
try:
    import torch, torch_npu
    out['runtime_import_ok'] = True
    out['runtime_versions'] = dict(torch=torch.__version__, torch_npu=torch_npu.__version__)
except Exception as exc:
    out['runtime_import_ok'] = False
    out['runtime_error_type'] = type(exc).__name__
print(json.dumps(out))
'''
        inner = 'ROOT=' + repr(ROOT) + '\n' + inner
        command = 'python3 -B -c ' + shlex.quote(inner)
        checked = call(['timeout', '50', 'docker', 'exec', CONTAINER, 'bash', '-lc', command], 55)
        result['container_probe_exit_code'] = checked['exit_code']
        if checked['exit_code'] == 0:
            try:
                result['environment'] = json.loads(checked['stdout'].splitlines()[-1])
            except Exception:
                result['environment_error'] = 'UNRECOGNIZED_OUTPUT'
        else:
            result['environment_error'] = checked.get('error', 'COMMAND_FAILED')
else:
    err = p['stderr'].decode('utf-8', errors='replace').lower()
    result['inspect_error'] = ('CONTAINER_NOT_FOUND' if 'no such' in err else p.get('error', 'DOCKER_ERROR'))

inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                 environments=[dict(name=HOST, ssh='local')])
p = call([sys.executable, '-B', '-c', CHECKER, '-'], 35, json.dumps(inventory).encode())
result['occupancy_exit_code'] = p['exit_code']
try:
    data = json.loads(p['stdout'])
    result['safe_to_use'] = p['exit_code'] == 0 and data.get('safe_to_use') is True
    result['devices'] = [dict(id=d['id'], state=d['state']) for e in data['environments'] for d in e['devices']]
except Exception:
    result['safe_to_use'] = False
    result['occupancy_error'] = p.get('error', 'UNRECOGNIZED_OUTPUT')
result['status'] = 'passed' if result.get('environment', {}).get('runtime_import_ok') and result.get('container', {}).get('running') else 'not_ready'
print(json.dumps(result))
