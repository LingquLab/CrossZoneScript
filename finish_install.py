#!/usr/bin/env python3
"""Finish ninja build + install of clock_34ce94e_noprof and check mpirun + existing run env on cluster."""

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
TARGET_COMMIT = "34ce94ede2144010bc1032e17fe9594502992ae5"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e"
INSTALL_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof"
W12_IP = "12.16.36.35"
TARGET_IPS = [
    "12.16.51.135", "12.16.57.27", "12.16.38.63", "12.16.39.43",
    "12.16.36.35", "12.16.29.212", "12.16.25.133", "12.16.46.106",
]

SH = f"""
set -euo pipefail
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
  set +u; source /usr/local/Ascend/cann-9.2.2/set_env.sh; set -u
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u
fi
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH

BLD=/tmp/tilexr/admin/build_34ce94e_noprof
INST={shlex.quote(INSTALL_DIR)}
REPO={shlex.quote(REMOTE_REPO)}

ninja -C "$BLD" -j 64
rm -rf "${{INST}}.tmp"
cmake --install "$BLD" --prefix "${{INST}}.tmp"
cp -f "$REPO/tests/moonep_combine_ht/tilexr_combine_ht_acl.json" "${{INST}}.tmp/bin/" 2>/dev/null || true
echo "{TARGET_COMMIT}" > "${{INST}}.tmp/.commit_sha"
rm -rf "${{INST}}.old"
if [ -d "$INST" ]; then mv "$INST" "${{INST}}.old"; fi
mv "${{INST}}.tmp" "$INST"
rm -rf "${{INST}}.old"

echo "===VERIFY_BIN==="
ls -la "$INST/bin" "$INST/lib"* 2>/dev/null || true
sha256sum "$INST/bin/tilexr_combine_ht_test"
"$INST/bin/tilexr_combine_ht_test" --mode host
echo "HOST_CONTRACT=PASS"
set +e
PROF_OUT=$("$INST/bin/tilexr_combine_ht_test" --mode pipeline --world 64 --rank 0 --device 0 --iterations 1 --profile /tmp/_chk_prof 2>&1)
echo "PROF_CHECK:$PROF_OUT"
set -e

echo "===PREV_RUN_ENV==="
ls -la /mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt4 2>/dev/null | head -n 20 || true
for f in /mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt4/*.sh /mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt4/hostfile*; do
  if [ -f "$f" ]; then echo "FILE:$f"; head -n 30 "$f"; fi
done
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
    r = subprocess.run(cmd, input=SH.encode("utf-8"), capture_output=True, timeout=300)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")

    # Refresh NFS cache on all 8 target workers
    if r.returncode == 0:
        refresh_sh = "; ".join(
            f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {ip} 'ls {INSTALL_DIR}/bin >/dev/null'"
            for ip in TARGET_IPS
        )
        subprocess.run(cmd[:-1] + [refresh_sh], capture_output=True, timeout=30)

    print(json.dumps({"ok": r.returncode == 0, "rc": r.returncode, "out": out[-8000:], "err": err[-1500:]}, ensure_ascii=False))
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
