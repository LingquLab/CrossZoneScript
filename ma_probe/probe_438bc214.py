#!/usr/bin/env python3
"""Fast read-only probe of 16-node ModelArts job 438bc214: per-worker idle NPUs, CANN/bisheng, SFS Turbo."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw  # noqa: E402

JOB = HERE / "ma_job_438bc214.txt"

def find_idle_npus(out: str):
    if not out or "Ascend950" not in out:
        return [], []
    present, busy = set(), set()
    in_proc = False
    for ln in out.splitlines():
        if "Process id" in ln and "NPU ID" in ln:
            in_proc = True
            continue
        if not ln.startswith("|"):
            continue
        parts = [p.strip() for p in ln.strip("|").split("|")]
        if not in_proc:
            if len(parts) >= 3 and parts[0].isdigit() and "Ascend950" in parts[1]:
                present.add(int(parts[0]))
        else:
            if "No running processes" in ln:
                continue
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                busy.add(int(parts[0]))
    return sorted(present - busy), sorted(busy)

parsed = mw.parse_job_text(JOB.read_text(encoding="utf-8"))
key_file = mw.resolve_key_file(parsed, None, None)

cmd = (
    "CANN=$(readlink -f /usr/local/Ascend/cann 2>/dev/null || ls -d /usr/local/Ascend/cann* 2>/dev/null | head -n 1); "
    "BISHENG=$(bash -lc 'source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || source /usr/local/Ascend/cann-9.2.2/set_env.sh 2>/dev/null; which bisheng 2>/dev/null' || echo NONE); "
    "echo \"__META__ CANN=$CANN BISHENG=$BISHENG\"; "
    "npu-smi info 2>&1"
)
res = mw.run_remote(parsed, key_file, (30000, 30200), 31000, cmd, None, timeout=90)
summary = []
total_idle = 0
for w in res.get("workers", []):
    out = w.get("stdout", "")
    idle, busy = find_idle_npus(out)
    total_idle += len(idle)
    meta = next((ln.strip() for ln in out.splitlines() if ln.startswith("__META__")), "")
    summary.append({
        "name": w.get("name"),
        "ok": w.get("ok"),
        "idle": idle,
        "busy": busy,
        "meta": meta if w.get("name") == "worker-0" else "",
        "nfs": [m.get("target") for m in w.get("shared_nfs_mounts", []) if isinstance(m, dict)] if w.get("name") == "worker-0" else [],
        "error": w.get("error"),
    })

print(json.dumps({
    "ok": True,
    "worker_count": len(summary),
    "total_idle_npus": total_idle,
    "workers": summary,
}, ensure_ascii=False))
