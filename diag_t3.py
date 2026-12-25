#!/usr/bin/env python3
"""Read T3 failure logs from cluster to diagnose root cause."""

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
C1={shlex.quote(RUN_DIR + '/cases/T3-intra2-red8-s1-w0-chunk256')}
C2={shlex.quote(RUN_DIR + '/cases/T3-intra2-red16-s1-w1-chunk256')}
echo "===C1_FILES==="
ls -la "$C1" 2>/dev/null || true
echo "===C1_SPEC==="
cat "$C1/spec.json" 2>/dev/null || true
echo "===C1_RESULTS==="
for f in "$C1"/rank-*.result.json; do
  [ -f "$f" ] || continue
  echo "FILE:$(basename "$f")"; cat "$f"; echo ""
done
echo "===C1_RANK0_LOG==="
tail -n 60 "$C1/rank-0.log" 2>/dev/null || echo "NO_LOG"
echo "===C2_RANK7_LOG==="
tail -n 40 "$C2/rank-7.log" 2>/dev/null || echo "NO_LOG"
"""
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(sh)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    print(json.dumps({"ok": r.returncode == 0, "out": r.stdout[-12000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
