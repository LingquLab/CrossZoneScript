#!/usr/bin/env python3
"""Check state of tilexr_clock_34ce94e repo and worker-12 build dir."""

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
W12_IP = "12.16.36.35"

SH = r"""
set -u
echo "===REPO==="
ls -la /mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e 2>/dev/null | head -n 20 || echo "NO_REPO"
cat /mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e/.commit_sha 2>/dev/null || true
echo "===INSTALL==="
ls -la /mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof* 2>/dev/null || echo "NO_INST"
echo "===W12_BLD==="
ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 12.16.36.35 '
ls -la /tmp/tilexr/admin/build_34ce94e_noprof 2>/dev/null | head -n 30 || echo "NO_BLD"
ls -la /tmp/tilexr/admin/build_34ce94e_noprof/src/moonep/combine_ht 2>/dev/null || true
if [ -f /tmp/tilexr/admin/build_34ce94e_noprof/CMakeCache.txt ]; then
  grep -E "^(CMAKE_CXX_COMPILER|ASCEND_HOME_PATH|TILEXR_ENABLE_PROFILING|TILEXR_BUILD_EP_COMBINE_HT):" /tmp/tilexr/admin/build_34ce94e_noprof/CMakeCache.txt || true
fi
'
echo "===W12_TEST_CMAKE==="
ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 12.16.36.35 '
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh 2>/dev/null || source /usr/local/Ascend/ascend-toolkit/set_env.sh 2>/dev/null || true
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH
which cmake ninja g++ bisheng 2>&1 || true
if [ -d /tmp/tilexr/admin/build_34ce94e_noprof ]; then
  ninja -C /tmp/tilexr/admin/build_34ce94e_noprof -j 16 tilexr_combine_ht_test 2>&1 | tail -n 60 || true
fi
'
"""


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"bash -lc {shlex.quote(SH)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    print(json.dumps({"rc": r.returncode, "out": r.stdout[-10000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
