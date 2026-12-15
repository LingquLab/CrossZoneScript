"""Stage a native IPC diagnostic using the original tested extension and data path."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

index = int(sys.argv[1])
files = json.load(sys.stdin)
base = Path("/dev/shm/ep16-send-4abdd6b8-v1-node" + str(index))
root = Path("/dev/shm/ep16-ipcpath-4abdd6b8-v2-node" + str(index))
assert (base / "revision.txt").read_text().strip() == "45eeffdc144a182250ca12b277b474cebe62fed2"
assert json.loads((base / "runtime_preflight.json").read_text())["exit"] == 0
api = json.loads((base / "ipc-api-inspect.json").read_text())
assert any("UB_MULTI_PORT_PATH 3" in line for line in api["macros"])
root.mkdir(exist_ok=False)
for name in ["src", "tmp", "logs"]:
    (root / name).mkdir()
shutil.copytree(base / "src/deep_gemm", root / "src/deep_gemm")
(root / "site").symlink_to(base / "site", target_is_directory=True)
for name in ["revision.txt", "runtime_preflight.json"]:
    shutil.copy2(base / name, root / name)
for name, source in files.items():
    (root / "src" / name).write_text(source)
header = root / "src/deep_gemm/include/deep_gemm/ep16_send.hpp"
original = header.read_text()
start = original.index("    const Route route(rank, worker);", original.index("__global__"))
end = original.index("    mega_moe::PipelineTimer<true>::mark(lane + 1);", start)
replacement = """    const uint64_t control = asc_load_dev(ticks + 63);
    const uint32_t peer = control & 31;
    const uint32_t senders = (control >> 8) & 255;
    if (worker == 0 && rank < senders) {
        Route route(rank, 0);
        route.peer = peer;
        if (control & (1ULL << 16)) offsets = ticks + 16;
        send_mem(buf, offsets, route, trace);
    }
"""
header.write_text(original[:start] + replacement + original[end:])
manifest = dict(base_revision=(root / "revision.txt").read_text().strip(),
                overlay="single worker; optional IPC offsets from ticks[0,16:32]",
                header_sha256=hashlib.sha256(header.read_bytes()).hexdigest(),
                files={name: hashlib.sha256(source.encode()).hexdigest()
                       for name, source in files.items()})
(root / "probe-manifest.json").write_text(json.dumps(manifest, indent=2))
command = '''source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh && g++ -std=c++17 -O2 -shared -fPIC -I"$ASCEND_HOME_PATH/include" ipc_bridge.cpp -L"$ASCEND_HOME_PATH/lib64" -lascendcl -ldl -o ../ipc_bridge.so'''
with (root / "logs/ipc-build.log").open("x") as log:
    result = subprocess.run(["bash", "-c", command], cwd=root / "src",
                            env=dict(os.environ, TMPDIR=str(root / "tmp")),
                            stdout=log, stderr=subprocess.STDOUT, timeout=60)
record = dict(node=index, root=str(root), compile_exit=result.returncode, manifest=manifest)
if result.returncode:
    record["errors"] = [s[:250] for s in (root / "logs/ipc-build.log").read_text().splitlines()
                        if "error" in s.lower()][-3:]
(root / "prepare.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
sys.exit(result.returncode)
