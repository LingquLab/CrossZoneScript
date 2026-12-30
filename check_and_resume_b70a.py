#!/usr/bin/env python3
"""Check if job b70ab04f (port 31266) is still alive; if so, resume the remaining 80 T3 cases."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31266}
KEY_PAIR = "public_huabei3_fp8"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261230_t1_fuseso_t3_b70a"


def run_entry(key_path, remote_cmd, timeout=45):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        remote_cmd,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    chk = run_entry(key_path, "echo ALIVE_OK && hostname", timeout=25)
    if chk.returncode != 0 or "ALIVE_OK" not in chk.stdout:
        print(json.dumps({
            "alive": False,
            "rc": chk.returncode,
            "err": (chk.stderr or chk.stdout)[-500:],
        }, ensure_ascii=False))
        return 0

    # Job is alive! Patch orchestrator on worker-0 to iterate all undone cases (6 failed + 74 unrun = 80), then start detached
    resume_sh = f"""
set -euo pipefail
RUN_DIR={shlex.quote(RUN_DIR)}
if [ -f "$RUN_DIR/orchestrator.pid" ]; then
  OLD_PID=$(cat "$RUN_DIR/orchestrator.pid" 2>/dev/null || true)
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "ALREADY_RUNNING=$OLD_PID"
    cat "$RUN_DIR/state.json" 2>/dev/null || true
    exit 0
  fi
fi

python3 - <<'PY'
from pathlib import Path
p = Path({RUN_DIR!r}) / "t1_fuseso_t3_orchestrator.py"
s = p.read_text(encoding="utf-8")
old = '''    idx = 0
    while idx < len(plan) and plan[idx]["case_id"] in done_ids:
        idx += 1

    save_state(plan, results, failures, "running", idx)
    batch_count = 0

    while idx < len(plan) and not STOP_REQUESTED:'''
new = '''    idx = 0
    save_state(plan, results, failures, "running", idx)
    batch_count = 0

    while idx < len(plan) and not STOP_REQUESTED:
        if plan[idx]["case_id"] in done_ids:
            idx += 1
            continue'''
if old in s:
    p.write_text(s.replace(old, new, 1), encoding="utf-8")
    print("PATCHED_RESUME_ALL_UNDONE=YES")
else:
    print("PATCHED_RESUME_ALL_UNDONE=ALREADY")
PY

# Backup old failures.jsonl so fresh retry failures are clean
if [ -f "$RUN_DIR/failures.jsonl" ]; then
  mv "$RUN_DIR/failures.jsonl" "$RUN_DIR/failures_round1.jsonl"
fi

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/usr/local/Ascend/cann-9.2.2/bin:/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH
export LD_LIBRARY_PATH=/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix/lib64:${{LD_LIBRARY_PATH:-}}
export PYTHONPYCACHEPREFIX=/tmp/tilexr/admin/pycache
mkdir -p /tmp/tilexr/admin/pycache

nohup python3 -u "$RUN_DIR/t1_fuseso_t3_orchestrator.py" </dev/null >>"$RUN_DIR/orchestrator.log" 2>&1 &
PID=$!
echo "$PID" > "$RUN_DIR/orchestrator.pid"
sleep 8
echo "PID=$PID ALIVE=$(kill -0 $PID 2>/dev/null && echo YES || echo NO)"
cat "$RUN_DIR/state.json" 2>/dev/null || true
tail -n 12 "$RUN_DIR/orchestrator.log" 2>/dev/null || true
"""
    r = run_entry(key_path, f"bash -lc {shlex.quote(resume_sh)}", timeout=60)
    print(json.dumps({
        "alive": True,
        "rc": r.returncode,
        "out": r.stdout[-5000:],
        "err": r.stderr[-1000:],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
