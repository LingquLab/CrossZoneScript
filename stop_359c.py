#!/usr/bin/env python3
"""Stop 359c T3 orchestrator cleanly, release NPUs immediately, and collect current progress."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 32364}
KEY_PAIR = "public_huabei3_fp8"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_t3_t9_359c"


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    remote_sh = f"""
set +e
RUN_DIR={shlex.quote(RUN_DIR)}
PID=""
if [ -f "$RUN_DIR/orchestrator.pid" ]; then
  PID=$(cat "$RUN_DIR/orchestrator.pid" 2>/dev/null || true)
fi
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
  kill -TERM "$PID" 2>/dev/null || true
fi
pkill -f "resume_t3_t9_orchestrator.py" 2>/dev/null || true
pkill -f "rank_worker.py" 2>/dev/null || true
pkill -f "tilexr_combine_ht_test" 2>/dev/null || true
pkill -f "msprof.*tilexr_combine_ht_test" 2>/dev/null || true
sleep 2
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
  kill -9 "$PID" 2>/dev/null || true
fi
pkill -9 -f "tilexr_combine_ht_test" 2>/dev/null || true
sleep 1
python3 - <<'PY'
import json, os, re, subprocess
from pathlib import Path
rd = Path({RUN_DIR!r})
pid = (rd / "orchestrator.pid").read_text().strip() if (rd / "orchestrator.pid").is_file() else ""
alive = False
if pid.isdigit():
    try:
        os.kill(int(pid), 0)
        alive = True
    except OSError:
        alive = False
state = json.loads((rd / "state.json").read_text()) if (rd / "state.json").is_file() else {{}}
results = []
if (rd / "results.jsonl").is_file():
    for ln in (rd / "results.jsonl").read_text().splitlines():
        if ln.strip():
            o = json.loads(ln)
            results.append([
                o["suite"], o["case_id"], o.get("fuse_so", 0),
                o["kernel_us"]["median"], o["kernel_us"]["max"],
                o["acl_us"]["median"], o["acl_us"]["max"], o["elapsed_sec"],
            ])
npu_pids = set()
for d in range(8):
    r = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(d)], capture_output=True, text=True)
    for p in re.findall(r"Process id\\s*:\\s*(\\d+)", r.stdout):
        npu_pids.add(p)
print(json.dumps({{
    "stopped": not alive,
    "pid": pid,
    "npu_active_pids": len(npu_pids),
    "state": state,
    "results_count": len(results),
    "results": results,
}}, ensure_ascii=False, separators=(",", ":")))
PY
"""
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(remote_sh)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
    if lines:
        print(lines[-1])
        return 0
    print(json.dumps({"ok": False, "rc": r.returncode, "out": r.stdout[-1000:], "err": r.stderr[-1000:]}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
