#!/usr/bin/env python3
"""Read-only probe of ModelArts 8-worker job: connectivity, idle NPUs, CANN/bisheng, SFS Turbo."""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "modelarts_workers.py"
JOB = HERE / "ma_job_new.txt"

def run_ma(*args):
    p = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=90
    )
    return p.returncode, p.stdout, p.stderr

# 1. Discover workers, NPU counts, NFS mounts
rc, out, err = run_ma("connect", "--input", str(JOB), "--json")
if rc != 0:
    print(json.dumps({"ok": False, "stage": "connect", "rc": rc, "stderr": err[-600:], "stdout": out[-600:]}, ensure_ascii=False))
    sys.exit(0)

conn = json.loads(out)
workers_summary = []
for w in conn.get("workers", []):
    workers_summary.append({
        "name": w.get("name"),
        "ok": w.get("ok"),
        "ssh_target": w.get("ssh_target"),
        "ssh_port": w.get("ssh_port"),
        "npu_count": w.get("npu_count"),
        "nfs_mounts": [m.get("target") for m in w.get("shared_nfs_mounts", []) if isinstance(m, dict)] or w.get("shared_nfs_mounts", []),
        "error": w.get("error"),
    })

# 2. Probe per-worker idle NPUs + CANN/bisheng on worker-0..7 (read-only)
probe_cmd = (
    "IDLE=$(npu-smi info 2>/dev/null | awk '/No running processes found in NPU/{printf \"%s,\", $8}' | sed 's/,$//'); "
    "BUSY=$(npu-smi info 2>/dev/null | awk '/^\\| [0-7] +[0-7] +\\| [0-9]+/{printf \"%s(%s),\", $2, $6}' | sed 's/,$//'); "
    "CHIP=$(npu-smi info 2>/dev/null | awk '/^\\| [0-7] +Ascend/{print $3; exit}'); "
    "CANN=$(readlink -f /usr/local/Ascend/cann 2>/dev/null || ls -d /usr/local/Ascend/ascend-toolkit/latest /usr/local/Ascend/cann* 2>/dev/null | head -n 1); "
    "BISHENG=$(bash -lc 'source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || source /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null; which bisheng 2>/dev/null' || echo NONE); "
    "echo \"CHIP=$CHIP IDLE=[$IDLE] BUSY=[$BUSY] CANN=$CANN BISHENG=$BISHENG\""
)
rc2, out2, err2 = run_ma("exec", "--input", str(JOB), "--cmd", probe_cmd)

lines = []
for ln in (out2 or "").splitlines():
    if "CHIP=" in ln or ln.startswith("[worker-") or "worker-" in ln:
        lines.append(ln.strip()[:220])

print(json.dumps({
    "ok": True,
    "worker_count": len(workers_summary),
    "workers": workers_summary,
    "exec_rc": rc2,
    "probe_lines": lines[:24],
    "exec_err": (err2 or "")[-300:] if rc2 != 0 else "",
}, ensure_ascii=False))
