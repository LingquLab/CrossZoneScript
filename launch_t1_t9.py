#!/usr/bin/env python3
"""Deploy and start t1_t9_orchestrator.py detached on worker-0, verify startup and initial state."""

import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31215}
KEY_PAIR = "public_huabei3_fp8"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof"


def run_entry(key_path, remote_cmd, timeout=90, stdin_bytes=None):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        remote_cmd,
    ]
    return subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout)


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    if not key_path:
        print(json.dumps({"ok": False, "error": f"key not found: {KEY_PAIR}"}))
        return 1

    orch_bytes = (SCRIPT_DIR / "t1_t9_orchestrator.py").read_bytes()

    # Upload orchestrator script
    up_cmd = (
        f"mkdir -p {shlex.quote(RUN_DIR)} && "
        f"cat > {shlex.quote(RUN_DIR + '/t1_t9_orchestrator.py')} && "
        f"chmod +x {shlex.quote(RUN_DIR + '/t1_t9_orchestrator.py')} && "
        f"echo UPLOAD_OK"
    )
    up = run_entry(key_path, up_cmd, timeout=60, stdin_bytes=orch_bytes)
    if up.returncode != 0 or b"UPLOAD_OK" not in up.stdout:
        print(json.dumps({"ok": False, "stage": "upload", "rc": up.returncode, "err": up.stderr.decode("utf-8", "replace")[-1000:]}))
        return 1

    # Kill any previous orchestrator for this run dir, then start detached
    start_sh = f"""
set -euo pipefail
RUN_DIR={shlex.quote(RUN_DIR)}
if [ -f "$RUN_DIR/orchestrator.pid" ]; then
  OLD_PID=$(cat "$RUN_DIR/orchestrator.pid" 2>/dev/null || true)
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    kill "$OLD_PID" 2>/dev/null || true
    sleep 2
  fi
fi
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/usr/local/Ascend/cann-9.2.2/bin:/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH
export LD_LIBRARY_PATH=/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/lib64:${{LD_LIBRARY_PATH:-}}
export PYTHONPYCACHEPREFIX=/tmp/tilexr/admin/pycache
mkdir -p /tmp/tilexr/admin/pycache
nohup python3 -u "$RUN_DIR/t1_t9_orchestrator.py" </dev/null >"$RUN_DIR/orchestrator.log" 2>&1 &
PID=$!
echo "$PID" > "$RUN_DIR/orchestrator.pid"
sleep 12
echo "PID=$PID ALIVE=$(kill -0 $PID 2>/dev/null && echo YES || echo NO)"
echo "===STATE==="
cat "$RUN_DIR/state.json" 2>/dev/null || echo "NO_STATE"
echo "===LOG==="
tail -n 40 "$RUN_DIR/orchestrator.log" 2>/dev/null || echo "NO_LOG"
"""
    r = run_entry(key_path, f"bash -lc {shlex.quote(start_sh)}", timeout=60)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    print(json.dumps({"ok": r.returncode == 0, "rc": r.returncode, "out": out[-6000:], "err": err[-1000:]}, ensure_ascii=False))
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
