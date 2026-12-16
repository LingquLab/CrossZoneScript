"""Use a task-local copy of the proven GCC12 device headers for Bisheng."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

index = int(sys.argv[1])
root = Path("/tmp") / ("ep-bandwidth-4abdd6b8-pod2-v1-node" + str(index))
record = json.loads((root / "prepare.json").read_text())
assert record["preflight_exit"] != 0 and not record["ready16"] and not record["ready32"]
assert any("stl_pair.h" in line for line in record["errors"])
compat = root / "gcc12-device-headers-v4"
compat.mkdir(exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode="r:gz") as archive:
    archive.extractall(compat, filter="data")
contract = json.loads((compat / "contract.json").read_text())
paths = [str(compat / name) for name in contract["directories"]]
assert paths and all(Path(p).is_dir() for p in paths)
environment = dict(os.environ, CPLUS_INCLUDE_PATH=":".join(paths),
                   EP_DEVICE_CPP_HEADERS=":".join(paths),
                   PYTHONPATH=str(root / "ep16/src") + ":" + str(root / "site"),
                   TMPDIR=str(root / "ep16/tmp"), PYTHONDONTWRITEBYTECODE="1", EP_STAGE_ROOT=str(root))
command = '''set -eu
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export CPLUS_INCLUDE_PATH="$EP_DEVICE_CPP_HEADERS"
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
nice -n 12 bash tests/ep16_send/compile.sh
python3 -c 'import deep_gemm,tilexr.clock;from deep_gemm import _C;assert hasattr(_C,"_ep16_send");assert hasattr(_C,"SymmBuffer")'
python3 tests/ep16_send/run.py --dry-run --output unused-cpu-only
cd "$EP_STAGE_ROOT/ep32/src"
env -u CPLUS_INCLUDE_PATH g++ -std=c++17 -O2 -shared -fPIC -I"$ASCEND_HOME_PATH/include" launcher.cpp -L"$ASCEND_HOME_PATH/lib64" -lascendcl -o ../launcher.so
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
with (root / "ep16/logs/compat-v4.log").open("x") as log:
    result = subprocess.run(["bash", "-c", command], cwd=root / "ep16/src", env=environment,
                            stdout=log, stderr=subprocess.STDOUT, timeout=220)
record["preflight_exit"] = result.returncode
record["ready16"] = record["ready32"] = result.returncode == 0
record["compiler_environment"] = dict(CPLUS_INCLUDE_PATH=":".join(paths))
record["gcc12_header_source"] = contract
record["errors"] = [line[:350] for line in (root / "ep16/logs/compat-v4.log").read_text(errors="replace").splitlines()
                    if any(s in line for s in ["error:", "Error:", "not found", "No such file"])][-4:]
if result.returncode == 0:
    record["ep32_sha256"] = {name: hashlib.sha256((root / "ep32" / name).read_bytes()).hexdigest()
                            for name in ["perf.o", "profile.o", "launcher.so"]}
for mode in ["ep16", "ep32"]:
    (root / mode / "runtime_preflight.json").write_text(json.dumps(dict(exit=result.returncode)))
(root / "ep32/manifest.json").write_text(json.dumps(record, indent=2))
(root / "prepare.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(result.returncode)
