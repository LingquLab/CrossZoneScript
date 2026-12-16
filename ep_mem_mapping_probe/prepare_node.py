"""Prepare the independent MEM layout comparison without starting an NPU."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

node = int(sys.argv[1])
payload = json.loads(sys.stdin.read())
assert node in (0, 1)
root = Path('/dev/shm/ep-mapping-4abdd6b8-v1-node' + str(node))
base = Path('/dev/shm/ep32-memprobe-4abdd6b8-v1-node' + str(node))
assert json.loads((base / 'runtime_preflight.json').read_text())['exit'] == 0
root.mkdir(exist_ok=False)
for name in ['src', 'tmp', 'logs']:
    (root / name).mkdir()
shutil.copytree(base / 'src/deep_gemm', root / 'src/deep_gemm', ignore=shutil.ignore_patterns('__pycache__'))
(root / 'site').symlink_to(base / 'site', target_is_directory=True)
for relative, content in payload['files'].items():
    path = root / 'src' / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8', newline='\n')
env = dict(os.environ, TMPDIR=str(root / 'tmp'), PYTHONPATH=str(root / 'src') + ':' + str(root / 'site'),
           PYTHONDONTWRITEBYTECODE='1')
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
bash tests/ep_mem_mapping_probe/compile.sh ..
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep_mem_mapping_probe -p 'test_*.py' -v
exec /usr/local/python3.12.13/bin/python3 -c 'import sys;sys.path.insert(0,"tests/ep_mem_mapping_probe");from memory import Native;from deep_gemm import _C;Native("../launcher.so");print("CPU_PREFLIGHT_OK")'
'''
with (root / 'logs/build.log').open('x') as log:
    result = subprocess.run(['bash', '-c', command], cwd=root / 'src', env=env,
                            stdout=log, stderr=subprocess.STDOUT, timeout=200)
record = dict(node=node, root=str(root), revision=payload['revision'],
              native_extension_baseline='45eeffdc144a182250ca12b277b474cebe62fed2',
              build_exit=result.returncode, npu_started=False)
if result.returncode == 0:
    for name in ['perf.o', 'profile.o']:
        check = subprocess.run(['readelf', '-SW', str(root / name)], capture_output=True, text=True, timeout=10)
        assert check.returncode == 0 and '.ascend.meta.ep_mem_mapping_probe' in check.stdout
    record['sha256'] = {name:hashlib.sha256((root / name).read_bytes()).hexdigest()
                        for name in ['perf.o','profile.o','launcher.so']}
    record['source_sha256'] = {name:hashlib.sha256(content.encode()).hexdigest()
                               for name,content in payload['files'].items()}
    record['extension_sha256'] = hashlib.sha256(next((root / 'src/deep_gemm').glob('_C*.so')).read_bytes()).hexdigest()
    record['status'] = 'PREPARED'
    (root / 'revision.txt').write_text(payload['revision'])
    (root / 'runtime_preflight.json').write_text(json.dumps(dict(exit=0, mode='CPU_ONLY')))
    (root / 'manifest.json').write_text(json.dumps(record, indent=2))
else:
    record['status'] = 'PREPARE_FAILED'
    record['errors'] = [line[:350] for line in (root / 'logs/build.log').read_text(errors='replace').splitlines()
                        if 'error' in line.lower()][-6:]
(root / 'prepare.json').write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(result.returncode)
