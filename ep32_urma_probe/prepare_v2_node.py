"""Stage the startup-only runner change, reusing verified native artifacts."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

node = int(sys.argv[1])
payload = json.loads(sys.stdin.read())
revision = payload['revision']
base = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v1-node' + str(node))
root = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v2-node' + str(node))
old = json.loads((base / 'manifest.json').read_text())
assert old['revision'] == '75e09b844c59f304e5becfd04eda1f6b29910449' and old['build_exit'] == 0
root.mkdir(exist_ok=False)
for folder in ['src', 'tmp', 'logs']:
    (root / folder).mkdir()
shutil.copytree(base / 'src/deep_gemm', root / 'src/deep_gemm', ignore=shutil.ignore_patterns('__pycache__'))
test = root / 'src/tests/ep32_urma_probe'
shutil.copytree(base / 'src/tests/ep32_urma_probe', test)
(test / 'runner.py').write_text(payload['runner'], encoding='utf-8', newline='\n')
(root / 'site').symlink_to(base / 'site', target_is_directory=True)
for name, expected in old['sha256'].items():
    assert hashlib.sha256((base / name).read_bytes()).hexdigest() == expected
    shutil.copy2(base / name, root / name)
assert len(list((root / 'src/deep_gemm').glob('_C*.so'))) == 1
extension = next((root / 'src/deep_gemm').glob('_C*.so'))
assert hashlib.sha256(extension.read_bytes()).hexdigest() == old['extension_sha256']
env = dict(os.environ, PYTHONPATH=str(root / 'src') + ':' + str(root / 'site'),
           TMPDIR=str(root / 'tmp'), PYTHONDONTWRITEBYTECODE='1')
check = '''import ctypes
from datetime import timedelta
import torch.distributed as dist
from deep_gemm import _C
assert hasattr(_C.SymmBuffer, '_urma_channel_ptr')
ctypes.CDLL('../launcher.so')
store=dist.TCPStore('127.0.0.1',0,1,True,timeout=timedelta(seconds=5))
store.set('ready/0','ok');store.wait(['ready/0'])
assert store.get('ready/0')==b'ok'
print('CPU_STARTUP_STORE_API_PASS')
'''
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
exec /usr/local/python3.12.13/bin/python3 -c '''
import shlex
with (root / 'logs/cpu-preflight.log').open('x') as log:
    result = subprocess.run(['bash', '-c', command + shlex.quote(check)], cwd=root / 'src', env=env,
                            stdout=log, stderr=subprocess.STDOUT, timeout=70)
record = dict(old, root=str(root), revision=revision,
              native_binary_revision=old['revision'], runner_revision=revision,
              runner_sha256=hashlib.sha256((test / 'runner.py').read_bytes()).hexdigest(),
              cpu_preflight_exit=result.returncode, npu_started=False,
              inherited_ld_preload=os.environ.get('LD_PRELOAD'))
record['source_sha256']['tests/ep32_urma_probe/runner.py'] = record['runner_sha256']
record['status'] = 'PREPARED' if result.returncode == 0 else 'PREPARE_FAILED'
(root / 'prepare.json').write_text(json.dumps(record, indent=2))
if result.returncode == 0:
    (root / 'revision.txt').write_text(revision)
    (root / 'manifest.json').write_text(json.dumps(record, indent=2))
    (root / 'runtime_preflight.json').write_text(json.dumps(dict(exit=0, mode='CPU_ONLY')))
print(json.dumps(dict(node=node, root=str(root), status=record['status'],
                      cpu_preflight_exit=result.returncode,
                      runner_sha256=record['runner_sha256'], npu_started=False,
                      inherited_ld_preload=record['inherited_ld_preload'])))
sys.exit(result.returncode)
