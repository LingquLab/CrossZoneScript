"""CPU-only staging, reusing byte-identical previously compiled MEM kernels."""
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
root = Path('/dev/shm/ep-tilexr-foundation-4abdd6b8-v1-node' + str(node))
base = Path('/dev/shm/ep-mapping-4abdd6b8-v1-node' + str(node))
old = json.loads((base / 'prepare.json').read_text())
assert old['status'] == 'PREPARED' and old['build_exit'] == 0
assert old['revision'] == '6c9b9f958487f308b5b5c06731c35eef2c19d862'
# Compiled artifacts are reused only when every input to them is unchanged.
for name in ['tests/ep_mem_mapping_probe/kernel.asc',
             'tests/ep_mem_mapping_probe/launcher.cpp',
             'deep_gemm/include/deep_gemm/ep16_send.hpp']:
    assert hashlib.sha256(payload['files'][name].encode()).hexdigest() == old['source_sha256'][name]
root.mkdir(exist_ok=False)
for name in ['src', 'tmp', 'logs']:
    (root / name).mkdir()
shutil.copytree(base / 'src/deep_gemm', root / 'src/deep_gemm', ignore=shutil.ignore_patterns('__pycache__'))
(root / 'site').symlink_to((base / 'site').resolve(), target_is_directory=True)
for name in ['perf.o', 'profile.o', 'launcher.so']:
    assert hashlib.sha256((base / name).read_bytes()).hexdigest() == old['sha256'][name]
    shutil.copyfile(base / name, root / name)
for relative, content in payload['files'].items():
    path = root / 'src' / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8', newline='\n')
env = dict(os.environ, TMPDIR=str(root / 'tmp'), PYTHONPATH=str(root / 'src') + ':' + str(root / 'site'),
           PYTHONDONTWRITEBYTECODE='1')
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep_mem_mapping_probe -p 'test_*.py' -v
exec /usr/local/python3.12.13/bin/python3 - <<'CHECK'
import ctypes as ct
import hashlib
from pathlib import Path
import sys
sys.path.insert(0, 'tests/ep_mem_mapping_probe')
from memory import Native
from tilexr_domain import LIBRARY_SHA256, CommArgsPrefix
from deep_gemm import _C
from tilexr import clock
Native('../launcher.so')
p=Path(clock.__file__).parent/'lib/libtile-comm.so'
assert hashlib.sha256(p.read_bytes()).hexdigest()==LIBRARY_SHA256
lib=ct.CDLL(str(p.resolve()))
for name in ['TileXRCommInitRankMemoryDomain','TileXRGetCommArgsHost','TileXRCommDestroy']:
    assert getattr(lib,name)
assert CommArgsPrefix.peers.offset==24
print('CPU_PREFLIGHT_OK_NO_NPU_INITIALIZATION')
CHECK
'''
with (root / 'logs/preflight.log').open('x') as log:
    r = subprocess.run(['bash', '-c', command], cwd=root / 'src', env=env,
                       stdout=log, stderr=subprocess.STDOUT, timeout=60)
record = dict(node=node, root=str(root), revision=payload['revision'],
              native_extension_baseline='45eeffdc144a182250ca12b277b474cebe62fed2',
              compiled_inputs_verified=True, artifacts_reused_from=old['revision'],
              build_exit=r.returncode, npu_started=False, sha256=old['sha256'],
              status='PREPARED' if r.returncode==0 else 'PREPARE_FAILED')
(root / 'prepare.json').write_text(json.dumps(record, indent=2))
if r.returncode==0:
    (root / 'revision.txt').write_text(payload['revision'])
    (root / 'runtime_preflight.json').write_text(json.dumps(dict(exit=0, mode='CPU_ONLY')))
    (root / 'manifest.json').write_text(json.dumps(record, indent=2))
else:
    record['errors']=(root/'logs/preflight.log').read_text(errors='replace').splitlines()[-10:]
print(json.dumps(record))
sys.exit(r.returncode)
