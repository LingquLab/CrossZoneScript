#!/usr/bin/env python3
"""Read cmake_fix.log / ninja_fix.log on worker-12."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31215}
KEY_PAIR = "public_huabei3_fp8"
W12_IP = "12.16.36.35"

SH = r"""
echo "===CMAKE==="
tail -n 30 /tmp/tilexr/admin/cmake_fix.log 2>/dev/null || echo "NO_CMAKE_LOG"
echo "===NINJA==="
tail -n 50 /tmp/tilexr/admin/ninja_fix.log 2>/dev/null || echo "NO_NINJA_LOG"
echo "===PATCH_CHK==="
ls -la /tmp/tilexr/admin/src_34ce94e_fix/src/ep/combine_ht/kernels/local_gather_worker.h 2>/dev/null || true
grep -n "fuse_so" /tmp/tilexr/admin/src_34ce94e_fix/src/ep/combine_ht/kernels/local_gather_worker.h 2>/dev/null | head -n 5 || true
"""


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    w12_cmd = f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {W12_IP} bash -s"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        w12_cmd,
    ]
    r = subprocess.run(cmd, input=SH.encode("utf-8"), capture_output=True, timeout=60)
    print(json.dumps({"ok": True, "out": r.stdout.decode("utf-8", "replace")[-6000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
