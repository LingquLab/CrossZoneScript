#!/usr/bin/env python3
"""Inspect /mnt/sfsturbo/tilexr/workspaces/admin/{builds,repos,installs,runs} for reusable 34ce94e build."""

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
WS=/mnt/sfsturbo/tilexr/workspaces/admin
for d in builds repos installs runs; do
  echo "===DIR:$d==="
  ls -lt "$WS/$d" 2>/dev/null | head -n 20
done
echo "===BUILD_CACHES==="
for c in "$WS"/builds/*/CMakeCache.txt "$WS"/repos/*/build*/CMakeCache.txt; do
  [ -f "$c" ] || continue
  echo "CACHE:$c"
  grep -E "^(TILEXR_ENABLE_PROFILING|TILEXR_BUILD_EP_COMBINE_HT|TILEXR_EP_COMBINE_HT_SIM_SEND|ASCEND_HOME_PATH|CMAKE_BUILD_TYPE|SOC_VERSION|CMAKE_INSTALL_PREFIX|CMAKE_C_COMPILER|CMAKE_CXX_COMPILER|TileXR_SOURCE_DIR):" "$c" || true
done
echo "===INSTALL_BINS==="
for b in "$WS"/installs/*/bin/tilexr_combine_ht_test "$WS"/builds/*/src/moonep/combine_ht/tilexr_combine_ht_test; do
  [ -f "$b" ] || continue
  ls -l "$b"
  sha256sum "$b"
done
echo "===REPO_COMMITS==="
for r in "$WS"/repos/*; do
  [ -d "$r" ] || continue
  echo -n "REPO:$r "
  if [ -d "$r/.git" ]; then
    git -C "$r" rev-parse --short HEAD 2>/dev/null || echo "nogit"
  else
    echo "no-.git"
  fi
done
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
