"""Build the EP32 URMA probe privately; do not initialize an accelerator."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tarfile

index = int(sys.argv[1])
revision = sys.argv[2]
assert index in range(4) and platform.machine() == 'aarch64'
root = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v1-node' + str(index))
base = Path('/dev/shm/ep32-memprobe-4abdd6b8-v1-node' + str(index))
assert json.loads((base / 'runtime_preflight.json').read_text())['exit'] == 0
root.mkdir(exist_ok=False)
for name in ['src', 'tmp', 'logs']:
    (root / name).mkdir()
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:gz') as archive:
    archive.extractall(root / 'src', filter='data')
(root / 'site').symlink_to(base / 'site', target_is_directory=True)
(root / 'revision.txt').write_text(revision)
env = dict(os.environ, TMPDIR=str(root / 'tmp'), PYTHONDONTWRITEBYTECODE='1',
           MAX_JOBS='1', DG_USE_LOCAL_VERSION='0',
           PYTHONPATH=str(root / 'src') + ':' + str(root / 'site'))
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
export CXX="$toolchain-g++" CC="$toolchain-gcc"
export CPATH="${CPATH:+$CPATH:}/usr/include"
nice -n 12 /usr/local/python3.12.13/bin/python3 setup.py build_ext --inplace
stdlib=$("$CXX" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
bash tests/ep32_urma_probe/compile.sh ..
bash tests/ep16_send/compile.sh
exec /usr/local/python3.12.13/bin/python3 -c 'import ctypes;from deep_gemm import _C;assert hasattr(_C.SymmBuffer,"_urma_channel_ptr");ctypes.CDLL("../launcher.so");print("CPU_PREFLIGHT_OK")'
'''
with (root / 'logs/build.log').open('x') as log:
    try:
        build = subprocess.Popen(['bash', '-c', command], cwd=root / 'src', env=env,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        code = build.wait(timeout=700)
    except subprocess.TimeoutExpired:
        os.killpg(build.pid, signal.SIGTERM)
        try:
            build.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(build.pid, signal.SIGKILL)
            build.wait(timeout=5)
        code = 124
record = dict(node=index, root=str(root), revision=revision, build_exit=code,
              npu_started=False, legacy_ep16_compile_included=True)
if code == 0:
    artifacts = ['perf.o', 'profile.o', 'launcher.so']
    extension = list((root / 'src/deep_gemm').glob('_C*.so'))
    assert len(extension) == 1
    for name in ['perf.o', 'profile.o']:
        check = subprocess.run(['readelf', '-SW', str(root / name)], capture_output=True, text=True, timeout=10)
        assert check.returncode == 0 and '.ascend.meta.ep32_urma_probe' in check.stdout
    record['sha256'] = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in artifacts}
    record['extension_sha256'] = hashlib.sha256(extension[0].read_bytes()).hexdigest()
    record['source_sha256'] = {name: hashlib.sha256((root / 'src' / name).read_bytes()).hexdigest()
        for name in ['csrc/backends/urma.hpp', 'csrc/apis/mega_moe.hpp',
                     'deep_gemm/include/deep_gemm/ep16_send.hpp',
                     'tests/ep32_urma_probe/kernel.asc', 'tests/ep32_urma_probe/runner.py']}
    record['status'] = 'PREPARED'
    (root / 'runtime_preflight.json').write_text(json.dumps(dict(exit=0, revision=revision, mode='CPU_ONLY')))
    (root / 'manifest.json').write_text(json.dumps(record, indent=2))
else:
    record['status'] = 'PREPARE_FAILED'
    record['errors'] = [line[:350] for line in (root / 'logs/build.log').read_text(errors='replace').splitlines()
                        if 'error:' in line.lower() or 'error generated' in line.lower()][-6:]
(root / 'prepare.json').write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(0 if code == 0 else 1)
