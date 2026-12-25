#!/usr/bin/env python3
"""Check existing builds under /mnt/sfsturbo/tilexr/workspaces/admin and CANN/driver/git availability."""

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

REMOTE_SH = r"""
set -u
echo "===ADMIN_WS==="
ls -la /mnt/sfsturbo/tilexr/workspaces/admin 2>/dev/null || echo "NO_ADMIN_WS"
find /mnt/sfsturbo/tilexr/workspaces/admin -maxdepth 4 \( -name "tilexr_combine_ht_test" -o -name "CMakeCache.txt" -o -name ".git" \) 2>/dev/null | head -n 50
echo "===OTHER_BUILDS==="
find /mnt/sfsturbo/tilexr/workspaces -maxdepth 5 -name "tilexr_combine_ht_test" 2>/dev/null | head -n 20
echo "===CANN_DRIVER==="
for f in /usr/local/Ascend/ascend-toolkit/latest/version.cfg /usr/local/Ascend/cann*/version.cfg /usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info /usr/local/Ascend/driver/version.info; do
  if [ -f "$f" ]; then echo "FILE:$f"; head -n 5 "$f"; fi
done
ls -d /usr/local/Ascend/* 2>/dev/null || true
which msprof 2>/dev/null || find /usr/local/Ascend -maxdepth 4 -name msprof 2>/dev/null | head -n 5
echo "===GIT_CHECK==="
if [ -d /mnt/sfsturbo/tilexr/workspaces/admin/repos/TileXR/.git ]; then
  git -C /mnt/sfsturbo/tilexr/workspaces/admin/repos/TileXR status -sb 2>/dev/null || true
  git -C /mnt/sfsturbo/tilexr/workspaces/admin/repos/TileXR log -n 3 --oneline 2>/dev/null || true
fi
echo "===CACHE_INFO==="
for c in $(find /mnt/sfsturbo/tilexr/workspaces/admin -maxdepth 4 -name "CMakeCache.txt" 2>/dev/null | head -n 10); do
  echo "CACHE:$c"
  grep -E "^(TILEXR_ENABLE_PROFILING|TILEXR_BUILD_EP_COMBINE_HT|TILEXR_EP_COMBINE_HT_SIM_SEND|ASCEND_HOME_PATH|CMAKE_BUILD_TYPE|SOC_VERSION):" "$c" || true
done
echo "===NET_PROXY==="
env | grep -i proxy || true
echo "===W12_CPU==="
ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 12.16.36.35 "nproc; free -h | head -n 2; df -h /tmp | tail -n 1" 2>/dev/null || true
"""


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(REMOTE_SH)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    print(json.dumps({"rc": r.returncode, "out": r.stdout[-12000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
