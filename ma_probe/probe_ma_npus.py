#!/usr/bin/env python3
"""Read-only check of npu-smi info format, chip type, SFS Turbo mount, and per-worker NPU occupancy."""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "modelarts_workers.py"
JOB = HERE / "ma_job_new.txt"

# 1. Inspect worker-0 raw npu-smi info + df -Th
cmd0 = "echo '---DF---'; df -Th | grep -E 'nfs|sfs|efs|mnt|File' || true; echo '---NPU---'; npu-smi info 2>&1"
p0 = subprocess.run(
    [sys.executable, str(SCRIPT), "exec", "--input", str(JOB), "--workers", "worker-0", "--cmd", cmd0],
    capture_output=True, text=True, timeout=60
)

# 2. Check all 8 workers for process lines in npu-smi info
cmd_all = (
    "OUT=$(npu-smi info 2>&1); "
    "PROCS=$(echo \"$OUT\" | awk '/Process id/{p=1; next} p && /^\\| *[0-9]+/{print}' | wc -l); "
    "NORUN=$(echo \"$OUT\" | grep -c 'No running processes' || true); "
    "CHIP=$(echo \"$OUT\" | grep -Eo 'Ascend[0-9A-Za-z_-]+' | head -n 1); "
    "echo \"CHIP=$CHIP PROC_ROWS=$PROCS NO_RUN_CNT=$NORUN\""
)
pa = subprocess.run(
    [sys.executable, str(SCRIPT), "exec", "--input", str(JOB), "--cmd", cmd_all],
    capture_output=True, text=True, timeout=60
)

w0_lines = [ln.rstrip() for ln in (p0.stdout or "").splitlines() if not ln.startswith(" ") or "|" in ln or "nfs" in ln.lower() or "mnt" in ln.lower() or "---" in ln]
all_lines = [ln.strip() for ln in (pa.stdout or "").splitlines() if "CHIP=" in ln or ln.startswith("=== worker-")]

print(json.dumps({
    "ok": p0.returncode == 0 and pa.returncode == 0,
    "worker0_detail": w0_lines[-45:],
    "all_workers": all_lines[:24],
}, ensure_ascii=False))
