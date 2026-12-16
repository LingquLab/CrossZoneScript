"""CPU-only stage/build for each EP32 host; no accelerator initialization."""
import hashlib
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile

index = int(sys.argv[1])
files = json.loads(sys.argv[2])
root = Path("/dev/shm/ep32-memprobe-4abdd6b8-v1-node" + str(index))
root.mkdir(exist_ok=False)
for name in ["src", "tmp", "logs"]:
    (root / name).mkdir()
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode="r:gz") as archive:
    archive.extractall(root, filter="data")
assert platform.machine() == "aarch64"
packages = {name: version(name) for name in ["torch", "torch_npu", "numpy"]}
assert packages["torch"] == "2.10.0+cpu" and packages["torch_npu"] == "2.10.0.post7"
header = root / "src/deep_gemm/include/deep_gemm/ep16_send.hpp"
original = header.read_text()
before = """template <bool Profile>
__aicore__ inline void send_mem(__gm__ uint8_t* buf, __gm__ int64_t* offsets, Route route,"""
after = """template <bool Profile, typename RouteType>
__aicore__ inline void send_mem(__gm__ uint8_t* buf, __gm__ int64_t* offsets, RouteType route,"""
assert original.count(before) == 1
header.write_text(original.replace(before, after))
for name, content in files.items():
    (root / "src" / name).write_text(content)
script = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
g++ -std=c++17 -O2 -shared -fPIC -I"$ASCEND_HOME_PATH/include" launcher.cpp -L"$ASCEND_HOME_PATH/lib64" -lascendcl -o ../launcher.so
for profile in false true; do
    if [ "$profile" = false ]; then output=perf; else output=profile; fi
    "$ASCEND_HOME_PATH/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only -std=c++20 \
        --cce-disable-vf-stack-reserved-ubuf -mllvm -cce-aicore-dcpreload-args=false \
        -DEP32_PROFILE="$profile" -Ideep_gemm/include \
        -I"$ASCEND_HOME_PATH/$(uname -m)-linux/asc/include/adv_api" kernel.asc -o "../$output.rel.o"
    "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
        -o "../$output.o" "../$output.rel.o"
done
'''
(root / "src/build.sh").write_text(script)
env = dict(os.environ, TMPDIR=str(root / "tmp"), PYTHONDONTWRITEBYTECODE="1")
with (root / "logs/build.log").open("x") as log:
    build = subprocess.run(["bash", "build.sh"], cwd=root / "src", env=env,
                           stdout=log, stderr=subprocess.STDOUT, timeout=180)
record = dict(node=index, root=str(root), build_exit=build.returncode, packages=packages,
              baseline_revision="45eeffdc144a182250ca12b277b474cebe62fed2", npu_started=False)
record["probe_source_revision"] = "55008d9b22dbe7248434edeaae18291d659ff4cb"
if build.returncode == 0:
    for name in ["perf.o", "profile.o"]:
        result = subprocess.run(["readelf", "-SW", str(root / name)], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0 and ".ascend.meta.ep32_mem_probe" in result.stdout
    record["sha256"] = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                        for name in ["perf.o", "profile.o", "launcher.so"]}
    record["header_sha256"] = hashlib.sha256(header.read_bytes()).hexdigest()
    record["source_sha256"] = {name: hashlib.sha256(content.encode()).hexdigest() for name, content in files.items()}
    (root / "revision.txt").write_text(record["baseline_revision"])
    (root / "runtime_preflight.json").write_text(json.dumps(dict(exit=0, mode="CPU_COMPILED")))
    (root / "manifest.json").write_text(json.dumps(record, indent=2))
else:
    record["errors"] = [line[:350] for line in (root / "logs/build.log").read_text(errors="replace").splitlines()
                        if "error:" in line][-4:]
(root / "prepare.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(build.returncode)
