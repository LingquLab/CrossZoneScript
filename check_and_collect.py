#!/usr/bin/env python3
"""Check T1-T9 orchestrator status and optionally collect all results.jsonl / failures.jsonl."""

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31215}
KEY_PAIR = "public_huabei3_fp8"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof"


def run_entry(key_path, remote_cmd, timeout=60):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        remote_cmd,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def main():
    mode = "status"
    if len(sys.argv) > 1:
        mode = sys.argv[1]
    # Also support JSON args passed via env or argv
    key_path = mw.find_private_key(KEY_PAIR)

    if mode == "collect":
        sh = f"""
set -u
RUN_DIR={shlex.quote(RUN_DIR)}
PID=$(cat "$RUN_DIR/orchestrator.pid" 2>/dev/null || echo "")
ALIVE="NO"
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then ALIVE="YES"; fi
python3 - <<'PY'
import json
from pathlib import Path
rd = Path({RUN_DIR!r})
state = json.loads((rd / "state.json").read_text()) if (rd / "state.json").is_file() else {{}}
results = []
if (rd / "results.jsonl").is_file():
    for ln in (rd / "results.jsonl").read_text().splitlines():
        if ln.strip():
            o = json.loads(ln)
            results.append([
                o["suite"], o["case_id"], o["ranks"], int(bool(o.get("clock_align"))),
                round(o["kernel_us"]["median"], 3), round(o["kernel_us"]["p95"], 3),
                round(o["acl_us"]["median"], 3), round(o["acl_us"]["p95"], 3),
                o.get("elapsed_sec", 0)
            ])
failures = []
if (rd / "failures.jsonl").is_file():
    for ln in (rd / "failures.jsonl").read_text().splitlines():
        if ln.strip():
            failures.append(json.loads(ln))
print("COLLECT_JSON:" + json.dumps({{"state": state, "results": results, "failures": failures}}, separators=(",", ":")))
PY
"""
    else:
        sh = f"""
set -u
RUN_DIR={shlex.quote(RUN_DIR)}
PID=$(cat "$RUN_DIR/orchestrator.pid" 2>/dev/null || echo "")
ALIVE="NO"
if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then ALIVE="YES"; fi
echo "PID=$PID ALIVE=$ALIVE"
echo "===STATE==="
cat "$RUN_DIR/state.json" 2>/dev/null || echo "NO_STATE"
echo "===LOG_TAIL==="
tail -n 35 "$RUN_DIR/orchestrator.log" 2>/dev/null || echo "NO_LOG"
echo "===FAILURES==="
tail -n 10 "$RUN_DIR/failures.jsonl" 2>/dev/null || echo "NONE"
"""

    r = run_entry(key_path, f"bash -lc {shlex.quote(sh)}", timeout=60)
    if mode == "collect":
        for line in r.stdout.splitlines():
            if line.startswith("COLLECT_JSON:"):
                print(line[len("COLLECT_JSON:"):])
                return 0
        print(json.dumps({"ok": False, "out": r.stdout[-4000:], "err": r.stderr[-1000:]}))
        return 1
    print(json.dumps({"ok": r.returncode == 0, "out": r.stdout[-8000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
