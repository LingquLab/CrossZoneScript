#!/usr/bin/env python3
"""Verify built artifacts across 8 target workers and parse exact superpod mapping from jobstart_hccl.json."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb"
TARGET_WORKERS = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]

TOPO_PY = """
import json, os, socket
rt = json.load(open("/user/config/jobstart_hccl.json"))
rl = rt.get("rank_list") or []
# Group every 8 ranks (one server) and inspect level_list
servers = []
for i in range(0, len(rl), 8):
    item = rl[i]
    levels = {lv.get("level"): (lv.get("net_layer"), lv.get("net_instance_id")) for lv in (item.get("level_list") or [])}
    servers.append({
        "rank0": item.get("rank_id"),
        "local_id": item.get("local_id"),
        "levels": levels,
    })
install_subdirs = sorted(os.listdir("/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb/install"))
lib_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb/install/lib64"
if not os.path.isdir(lib_dir):
    lib_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb/install/lib"
libs = sorted(os.listdir(lib_dir)) if os.path.isdir(lib_dir) else []
# Check startup.json/configuration.json safely (keys and small metadata)
tdir = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
cfg = json.load(open(f"{tdir}/configuration.json")) if os.path.isfile(f"{tdir}/configuration.json") else None
print("__TOPO__" + json.dumps({
    "host": socket.gethostname(),
    "rank_count": len(rl),
    "sample_rank0": rl[0] if rl else None,
    "servers": servers,
    "install_subdirs": install_subdirs,
    "libs": libs,
    "train_cfg": cfg,
}, ensure_ascii=False))
"""

def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")

    check_cmd = (
        f"test -x '{REPO}/bin/urma_bench' && test -f '{REPO}/bin/urma_coalesce_kernel.o' "
        f"&& (test -d '{REPO}/install/lib64' || test -d '{REPO}/install/lib') "
        "&& echo \"OK $(hostname)\""
    )
    ref = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=check_cmd, selected_workers=TARGET_WORKERS, timeout=60,
    )
    b64 = base64.b64encode(TOPO_PY.encode("utf-8")).decode("ascii")
    topo_res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'",
        selected_workers=["worker-0"], timeout=60,
    )
    topo = None
    for line in (topo_res["workers"][0].get("stdout") or "").splitlines():
        if "__TOPO__" in line:
            topo = json.loads(line.split("__TOPO__", 1)[1])
    print(json.dumps({
        "artifacts_ok": ref.get("all_ok"),
        "workers": {w["name"]: (w.get("stdout") or "").strip() for w in ref.get("workers", [])},
        "topo": topo,
    }, ensure_ascii=False))
    if not ref.get("all_ok"):
        sys.exit(1)

if __name__ == "__main__":
    main()
