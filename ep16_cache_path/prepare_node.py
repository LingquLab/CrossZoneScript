"""Stage only an HCCL single-worker cache-policy overlay; no IPC exports."""
import hashlib
import json
from pathlib import Path
import shutil
import os
import subprocess
import sys

index = int(sys.argv[1])
files = json.load(sys.stdin)
source = files["probe_runner.py"]
base = Path("/dev/shm/ep16-send-4abdd6b8-v1-node" + str(index))
root = Path("/dev/shm/ep16-cachepath-4abdd6b8-v2-node" + str(index))
assert (base / "revision.txt").read_text().strip() == "45eeffdc144a182250ca12b277b474cebe62fed2"
root.mkdir(exist_ok=False)
for name in ["src", "tmp", "logs"]:
    (root / name).mkdir()
shutil.copytree(base / "src/deep_gemm", root / "src/deep_gemm")
(root / "site").symlink_to(base / "site", target_is_directory=True)
for name in ["revision.txt", "runtime_preflight.json"]:
    shutil.copy2(base / name, root / name)
for name, content in files.items():
    (root / "src" / name).write_text(content)
with (root / "logs/observer-build.log").open("x") as log:
    build = subprocess.run(["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                            "signal_observer.c", "-o", "../signal_observer.so"],
                           cwd=root / "src", env=dict(os.environ, TMPDIR=str(root / "tmp")),
                           stdout=log, stderr=subprocess.STDOUT, timeout=30)
assert build.returncode == 0, "Signal observer CPU compile failed"
header = root / "src/deep_gemm/include/deep_gemm/ep16_send.hpp"
text = header.read_text()
old = "    __ubuf__ uint8_t data[2 * kBytes];"
assert text.count(old) == 1
text = text.replace(old, "    const bool not_alloc = asc_load_dev(trace.ticks + 63) & (1ULL << 16);\n" + old)
old = "        copy_ub_to_gm(dst + i * kBytes, ub, 1, kBytes, kBytes);"
assert text.count(old) == 1
text = text.replace(old, """        if (not_alloc)
            copy_ub_to_gm(dst + i * kBytes, ub, 1, kBytes, kBytes,
                          asc_store_l2_cache_mode::NOTALLOC_CLEAN);
        else
            copy_ub_to_gm(dst + i * kBytes, ub, 1, kBytes, kBytes);""")
start = text.index("    const Route route(rank, worker);", text.index("__global__"))
end = text.index("    mega_moe::PipelineTimer<true>::mark(lane + 1);", start)
text = text[:start] + """    const uint64_t control = asc_load_dev(ticks + 63);
    const uint32_t peer = control & 31;
    const uint32_t senders = (control >> 8) & 255;
    if (worker == 0 && rank < senders) {
        Route route(rank, 0);
        route.peer = peer;
        send_mem(buf, offsets, route, trace);
    }
""" + text[end:]
header.write_text(text)
record = dict(node=index, root=str(root), base_revision=(root / "revision.txt").read_text().strip(),
              header_sha256=hashlib.sha256(header.read_bytes()).hexdigest(),
              runner_sha256=hashlib.sha256(source.encode()).hexdigest(),
              observer_sha256=hashlib.sha256((root / "signal_observer.so").read_bytes()).hexdigest(),
              overlay="single HCCL MEM worker, store policy from ticks[0,63] bit 16")
(root / "probe-manifest.json").write_text(json.dumps(record, indent=2))
print(json.dumps(record))
