#!/usr/bin/env python3
"""Collect all T1-T9 results, state, failures, and tail of orchestrator.log from worker-0."""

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


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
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
            f = json.loads(ln)
            failures.append({{"case_id": f.get("case_id"), "suite": f.get("suite"), "error": str(f.get("error", ""))[:200]}})
log_tail = ""
if (rd / "orchestrator.log").is_file():
    lines = (rd / "orchestrator.log").read_text(errors="replace").splitlines()
    log_tail = "\\n".join(lines[-25:])
print("COLLECT_JSON:" + json.dumps({{
    "pid": {repr("")},
    "state": state,
    "results_count": len(results),
    "results": results,
    "failures": failures,
    "log_tail": log_tail
}}, separators=(",", ":"), ensure_ascii=False))
PY
echo "ALIVE_CHECK=$ALIVE PID=$PID"
"""
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(sh)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    alive_line = ""
    payload = None
    for line in r.stdout.splitlines():
        if line.startswith("COLLECT_JSON:"):
            payload = json.loads(line[len("COLLECT_JSON:"):])
        elif line.startswith("ALIVE_CHECK="):
            alive_line = line
    if payload is None:
        print(json.dumps({"ok": False, "rc": r.returncode, "out": r.stdout[-4000:], "err": r.stderr[-1000:]}))
        return 1
    payload["alive_check"] = alive_line
    out_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    # Keep within 60KB direct-output limit
    if len(out_str.encode("utf-8")) > 58000:
        payload["truncated"] = True
        payload["results"] = payload["results"][:300]
        out_str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    print(out_str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
