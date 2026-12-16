"""在私有目录准备固定版本的 GEMM EP16 用例，仅执行 CPU 编译和兼容性检查。"""
import hashlib
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile

assert platform.machine() == 'aarch64' and sys.version_info[:2] == (3, 12)
suffix = int(sys.argv[1])
assert suffix in [53, 54, 55, 56, 65, 66, 67, 68]
parent = next((p for p in [Path('/dev/shm'), Path('/tmp'), Path('/workspace')]
               if p.is_dir() and shutil.disk_usage(p).free >= 2*1024**3), None)
assert parent is not None, 'No private staging filesystem with 2 GiB free'
root = parent/('gemm-ep16-jettycache-4abdd6b8-v1-node'+str(suffix))
root.mkdir(exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:gz') as archive:
    archive.extractall(root, filter='data')
payload = json.loads((root/'source_payload.json').read_text())
assert payload['revision'] == '1df84331f0cb5349e7944068a254dc84d6bbf58a'
work = root/'ep16'
for relative, content in payload['files'].items():
    path = work/'src'/relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8', newline='\n')
for relative, expected in payload['native_source_sha256'].items():
    assert hashlib.sha256((work/'src'/relative).read_bytes()).hexdigest() == expected, relative
for name in ['logs', 'tmp']:
    (work/name).mkdir()
packages = {name: version(name) for name in ['torch','torch_npu','numpy']}
assert packages == dict(torch='2.10.0+cpu', torch_npu='2.10.0.post7', numpy='1.26.4')
sdk = Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
assert str(sdk) == '/usr/local/Ascend/cann-9.3.0.P257'
environment = dict(os.environ, PYTHONPATH=str(work/'src')+':'+str(work/'site'),
                   TMPDIR=str(work/'tmp'), PYTHONDONTWRITEBYTECODE='1', OMP_NUM_THREADS='1')
command = '''set -eu
source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
nice -n 12 bash tests/ep16_send/compile.sh
python3 -c 'import deep_gemm,tilexr.clock;from deep_gemm import _C;assert hasattr(_C,"_ep16_send");assert hasattr(_C,"SymmBuffer")'
python3 -m unittest discover -s tests/ep16_send -p test_cpu.py -v
python3 tests/ep16_send/run.py --dry-run --output unused-cpu-only
'''
with (work/'logs/prepare.log').open('x') as log:
    completed = subprocess.run(['bash','-c',command], cwd=work/'src', env=environment,
                               stdout=log, stderr=subprocess.STDOUT, timeout=190)
artifacts = [p for p in (work/'src/deep_gemm').glob('_C*.so')]
artifacts += [p for p in (work/'site').rglob('*') if p.is_file() and p.suffix in ['.so','.o']]
record = dict(root=str(root), revision=payload['revision'],
              native_baseline_revision=payload['native_baseline_revision'],
              native_source_files_verified=len(payload['native_source_sha256']),
              ready16=completed.returncode == 0 and len(list((work/'src/deep_gemm').glob('_C*.so'))) == 1,
              preflight_exit=completed.returncode, npu_started=False, python=sys.executable,
              sdk_env=str(sdk/'set_env.sh'), packages=packages,
              binary_sha256={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in artifacts},
              source_sha256={k:hashlib.sha256(v.encode()).hexdigest() for k,v in payload['files'].items()})
if completed.returncode:
    record['errors'] = [s[:350] for s in (work/'logs/prepare.log').read_text(errors='replace').splitlines()
                        if any(w in s for w in ['error:', 'Error:', 'not found', 'No such file'])][-6:]
(work/'runtime_preflight.json').write_text(json.dumps(dict(exit=completed.returncode)))
(root/'prepare.json').write_text(json.dumps(record, indent=2))
print(json.dumps(record))
raise SystemExit(0 if record['ready16'] else 1)
