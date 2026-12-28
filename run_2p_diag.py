import os
import re
import subprocess
import sys

import deploy_and_build


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def ssh_cmd(key: str, remote_cmd: str) -> list[str]:
    return [
        "ssh", "-i", key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        "-p", "30350",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        remote_cmd,
    ]


def main() -> int:
    rc = deploy_and_build.main()
    if rc != 0:
        return rc

    key = os.path.join(os.path.expanduser("~"), ".ssh", "public_huabei3_fp8.pem")
    remote_sh = r"""
set +e
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
export LD_LIBRARY_PATH="${TILEXR_PREFIX}/lib64:${LD_LIBRARY_PATH:-}"
export PYTHONPYCACHEPREFIX="/tmp/tilexr/admin/nic_hbm_pycache"
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_diag"
mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH"
OUT_BASE="/mnt/sfsturbo/tilexr/workspaces/admin/runs/nic_hbm_bench/diag_2p"
rm -rf "$OUT_BASE"
mkdir -p "$OUT_BASE"
cd /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench
echo "=== RUN_2P_DIAG ==="
python3 run_nic_hbm_bench.py \
  --nnodes 1 --node-rank 0 --local-ranks 2 --device-ids 0,1 \
  --transport clos --suite quick --nic-qps 8 --total-mb 32 --trials 3 --cold-l2 1 \
  --timeout 120 --out-dir "$OUT_BASE" --tag diag_2p --skip-build 2>&1
RC=$?
echo "DIAG_RC=$RC"
if [ -f "$OUT_BASE/nic_hbm_results.md" ]; then
  echo "=== MD ==="
  cat "$OUT_BASE/nic_hbm_results.md"
fi
exit 0
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=180)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== RUN_2P_DIAG ==="):
            start = i
            break
    print("\n".join(lines[start:])[:40000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
