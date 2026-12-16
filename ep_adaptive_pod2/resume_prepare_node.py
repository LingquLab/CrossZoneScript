"""Resume only the missing SDK build/preflight after verified extraction."""
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys

index = int(sys.argv[1])
files = json.load(sys.stdin)
root = Path("/tmp") / ("ep-bandwidth-4abdd6b8-pod2-v1-node" + str(index))
assert root.is_dir() and not (root / "prepare.json").exists()
marker = root / "resume-v2.json"
with marker.open("x") as stream:
    stream.write(json.dumps(dict(status="STARTED", npu_started=False)))
ep16_header = root / "ep16/src/deep_gemm/include/deep_gemm/ep16_send.hpp"
ep32_header = root / "ep32/src/deep_gemm/include/deep_gemm/ep16_send.hpp"
assert hashlib.sha256(ep16_header.read_bytes()).hexdigest() == "f00307b9e74ab532f7ff0003f65dd50b3068e7811fa9b4e62cd0840b9cd28674"
assert hashlib.sha256(ep32_header.read_bytes()).hexdigest() == "ab8591b66c31c3a33901454f3424d85217f58469bd86a754d6813ae5bb457854"
for name, source in files.items():
    (root / "ep32/src" / name).write_text(source)
sdk_env = Path("/usr/local/Ascend/cann-9.3.0/set_env.sh")
assert sdk_env.is_file()
packages = {name: version(name) for name in ["torch", "torch_npu", "numpy"]}
assert packages["torch"] == "2.10.0+cpu" and packages["torch_npu"] == "2.10.0.post7"
record = dict(node=index, host="7.248.102." + str(65 + index), port=22,
              container="deepep_test_zzy", root=str(root), python=sys.executable,
              sdk_env=str(sdk_env), packages=packages, npu_started=False,
              ep16_source_revision="5b27f42a3d19402ca8abe612bbcf40c80fc8c7e0",
              ep32_source_revision="1b7a0bf9d623567ca948b4869b2495dc488c010c",
              native_baseline_revision="45eeffdc144a182250ca12b277b474cebe62fed2",
              environment_difference="Current POD uses CANN 9.3.0; previous POD used P257")
environment = dict(os.environ, PYTHONPATH=str(root / "ep16/src") + ":" + str(root / "site"),
                   TMPDIR=str(root / "ep16/tmp"), PYTHONDONTWRITEBYTECODE="1", EP_STAGE_ROOT=str(root))
command = '''set -eu
source /usr/local/Ascend/cann-9.3.0/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
nice -n 12 bash tests/ep16_send/compile.sh
python3 -c 'import deep_gemm,tilexr.clock;from deep_gemm import _C;assert hasattr(_C,"_ep16_send");assert hasattr(_C,"SymmBuffer")'
python3 tests/ep16_send/run.py --dry-run --output unused-cpu-only
cd "$EP_STAGE_ROOT/ep32/src"
g++ -std=c++17 -O2 -shared -fPIC -I"$ASCEND_HOME_PATH/include" launcher.cpp -L"$ASCEND_HOME_PATH/lib64" -lascendcl -o ../launcher.so
for profile in false true; do
    if [ "$profile" = false ]; then output=perf; else output=profile; fi
    nice -n 12 "$ASCEND_HOME_PATH/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only -std=c++20 \
        --cce-disable-vf-stack-reserved-ubuf -mllvm -cce-aicore-dcpreload-args=false \
        -DEP32_PROFILE="$profile" -Ideep_gemm/include \
        -I"$ASCEND_HOME_PATH/$(uname -m)-linux/asc/include/adv_api" kernel.asc -o "../$output.rel.o"
    "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file -o "../$output.o" "../$output.rel.o"
done
python3 -c 'import ctypes;ctypes.CDLL("../launcher.so")'
'''
with (root / "ep16/logs/resume-v2.log").open("x") as log:
    result = subprocess.run(["bash", "-c", command], cwd=root / "ep16/src", env=environment,
                            stdout=log, stderr=subprocess.STDOUT, timeout=220)
record["preflight_exit"] = result.returncode
record["ready16"] = record["ready32"] = result.returncode == 0
if result.returncode:
    record["errors"] = [line[:350] for line in (root / "ep16/logs/resume-v2.log").read_text(errors="replace").splitlines()
                        if "error:" in line or "Error:" in line][-4:]
else:
    record["ep32_sha256"] = {name: hashlib.sha256((root / "ep32" / name).read_bytes()).hexdigest()
                            for name in ["perf.o", "profile.o", "launcher.so"]}
for mode in ["ep16", "ep32"]:
    (root / mode / "runtime_preflight.json").write_text(json.dumps(dict(exit=result.returncode)))
(root / "ep32/manifest.json").write_text(json.dumps(record, indent=2))
(root / "prepare.json").write_text(json.dumps(record, indent=2))
marker.write_text(json.dumps(dict(status="COMPLETE" if result.returncode == 0 else "FAILED", npu_started=False)))
print(json.dumps(record))
sys.exit(result.returncode)
