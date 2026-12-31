#!/usr/bin/env python3
"""Collect state, results, failures, and log tail from job 359c3b01 (port 32364)."""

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
    remote_py = f"""
import json, os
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
failures = []
if (rd / "failures.jsonl").is_file():
    for ln in (rd / "failures.jsonl").read_text().splitlines():
        if ln.strip():
            failures.append(json.loads(ln))
log_tail = ""
if (rd / "orchestrator.log").is_file():
    lines = (rd / "orchestrator.log").read_text().splitlines()
    log_tail = "\\n".join(lines[-20:])
print(json.dumps({{
    "pid": pid, "alive": alive, "state": state,
    "results_count": len(results), "results": results,
    "failures": failures, "log_tail": log_tail,
}}, ensure_ascii=False, separators=(",", ":")))
"""
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"python3 -c {shlex.quote(remote_py)}",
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
