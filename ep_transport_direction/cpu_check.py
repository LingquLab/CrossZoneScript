"""Check interpreter/library/artifact compatibility without device initialization."""
import ctypes
import hashlib
import json
from pathlib import Path
import platform
import sys
from importlib.metadata import version

root = Path(sys.argv[1])
assert platform.machine() == 'aarch64' and sys.version_info[:2] == (3, 12)
record = json.loads((root / 'manifest.json').read_text())
for relative, expected in record['binary_sha256'].items():
    assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == expected, relative
from deep_gemm import _C
from tilexr import clock
assert hasattr(_C.SymmBuffer, '_urma_channel_ptr')
for mode in ['mem', 'urma16', 'urma32']:
    ctypes.CDLL(str(root / mode / 'launcher.so'))
clock_hash = hashlib.sha256(Path(clock.__file__).read_bytes()).hexdigest()
assert clock_hash == '0de6f9e3671b30855bd5e4a2f8280811f363d27ff7ea6aa6b8eb7ee73ed05ba2'
print(json.dumps(dict(cpu_preflight_exit=0,npu_started=False,python=sys.version.split()[0],
    executable=sys.executable,sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
    packages={name:version(name) for name in ['torch','torch_npu','numpy']},clock_module_sha256=clock_hash)))
