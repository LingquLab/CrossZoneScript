"""Stage separate original-EP16 and matched-EP32 packages in private disk space."""
import ctypes
import hashlib
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

index = int(sys.argv[1])
files = json.loads(sys.argv[2])
parents = [Path("/tmp"), Path("/workspace")]
parent = next((p for p in parents if p.is_dir() and shutil.disk_usage(p).free >= 2 * 1024**3), None)
assert parent is not None, "No task disk with at least 2 GiB free; do not use 64 MiB /dev/shm"
root = parent / ("ep-bandwidth-4abdd6b8-pod2-v1-node" + str(index))
root.mkdir(exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode="r:gz") as archive:
    archive.extractall(root, filter="data")
base = root / "ep16/src/deep_gemm"
assert base.is_dir()
shutil.copytree(base, root / "ep32/src/deep_gemm", copy_function=os.link)
header = root / "ep32/src/deep_gemm/include/deep_gemm/ep16_send.hpp"
original = header.read_text()
assert hashlib.sha256(original.encode()).hexdigest() == "f00307b9e74ab532f7ff0003f65dd50b3068e7811fa9b4e62cd0840b9cd28674"
before = """template <bool Profile>
__aicore__ inline void send_mem(__gm__ uint8_t* buf, __gm__ int64_t* offsets, Route route,"""
after = """template <bool Profile, typename RouteType>
__aicore__ inline void send_mem(__gm__ uint8_t* buf, __gm__ int64_t* offsets, RouteType route,"""
assert original.count(before) == 1
header.unlink()  # Do not modify the original EP16 inode.
header.write_text(original.replace(before, after))
assert (base / "include/deep_gemm/ep16_send.hpp").read_text() == original
for mode in ["ep16", "ep32"]:
    for name in ["logs", "tmp"]:
        (root / mode / name).mkdir(parents=True, exist_ok=True)
    (root / mode / "site").symlink_to(root / "site", target_is_directory=True)
for name, source in files.items():
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
sdk_env = Path("/usr/local/Ascend/cann-9.3.0.P257/set_env.sh")
assert sdk_env.is_file(), "Matching CANN P257 environment is required"
packages = {name: version(name) for name in ["torch", "torch_npu", "numpy"]}
assert packages["torch"] == "2.10.0+cpu" and packages["torch_npu"] == "2.10.0.post7"
record = dict(node=index, host="7.248.102." + str(65 + index), port=22,
              container="deepep_test_zzy", root=str(root), python=sys.executable,
              sdk_env=str(sdk_env), packages=packages, npu_started=False,
              ep16_source_revision="5b27f42a3d19402ca8abe612bbcf40c80fc8c7e0",
              ep32_source_revision="1b7a0bf9d623567ca948b4869b2495dc488c010c",
              native_baseline_revision="45eeffdc144a182250ca12b277b474cebe62fed2",
              original_mem_sha256=hashlib.sha256(original.encode()).hexdigest(),
              source_sha256={name:hashlib.sha256(source.encode()).hexdigest() for name,source in files.items()})
for name, expected in {"perf.o":"1c24b2cea2a6e70b2122d06f3b9411da56e5e48773703ce5d249349fdc26092f",
                       "profile.o":"d1f365aaf2ac622cb4ee3ca7799b0efc2ae4498dc72043c6ed909f0d34141525",
                       "launcher.so":"cc5379533c37099a44f979eea3cebbe1e90751f5dd012457c36403baced0567a"}.items():
    assert hashlib.sha256((root / "ep32" / name).read_bytes()).hexdigest() == expected
(root / "ep32/manifest.json").write_text(json.dumps(record, indent=2))
environment = dict(os.environ, PYTHONPATH=str(root / "ep16/src") + ":" + str(root / "site"),
                   TMPDIR=str(root / "ep16/tmp"), PYTHONDONTWRITEBYTECODE="1")
command = '''set -eu
source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
nice -n 12 bash tests/ep16_send/compile.sh
python3 -c 'import deep_gemm,tilexr.clock;from deep_gemm import _C;assert hasattr(_C,"_ep16_send");assert hasattr(_C,"SymmBuffer")'
python3 tests/ep16_send/run.py --dry-run --output unused-cpu-only
'''
with (root / "ep16/logs/prepare.log").open("x") as log:
    result = subprocess.run(["bash", "-c", command], cwd=root / "ep16/src", env=environment,
                            stdout=log, stderr=subprocess.STDOUT, timeout=180)
record["preflight_exit"] = result.returncode
if result.returncode:
    record["errors"] = [line[:300] for line in (root / "ep16/logs/prepare.log").read_text(errors="replace").splitlines()
                        if "error:" in line or "Error:" in line][-4:]
record["ready16"] = record["ready32"] = result.returncode == 0
for mode in ["ep16", "ep32"]:
    (root / mode / "runtime_preflight.json").write_text(json.dumps(dict(exit=result.returncode)))
(root / "prepare.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(result.returncode)
