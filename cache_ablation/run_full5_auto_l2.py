#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KEY_PATH = str(Path.home() / ".ssh" / "public_huabei3_fp8.pem")
HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "32019"
NULL_DEV = "NUL" if os.name == "nt" else "/dev/null"
SSH_BIN = shutil.which("ssh") or "ssh"
SSH_BASE = [
    SSH_BIN, "-i", KEY_PATH,
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", f"UserKnownHostsFile={NULL_DEV}",
    "-o", "ConnectTimeout=15",
    "-p", PORT,
    HOST,
]

REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"
BUILD_DIR="/tmp/tilexr/d00943142/full5_auto_l2_build"
LOG_ROOT="/tmp/tilexr/d00943142/full5_auto_l2_logs"
RUN_ARCHIVE="/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/full5_auto_l2_a4ddef3.log"
mkdir -p "$BUILD_DIR" "$LOG_ROOT" "$(dirname "$RUN_ARCHIVE")"

# 1. Confirm all 8 NPUs on worker-0 are idle
for d in 0 1 2 3 4 5 6 7; do
  if ! npu-smi info -t proc-mem -i "$d" 2>&1 | grep -q "No process in device"; then
    echo "NPU_BUSY dev=$d" >&2
    exit 4
  fi
done

# 2. Auto-locate a valid TileXR install prefix with headers + libtile-comm.so
TILEXR_PREFIX=""
for cand in \
  /mnt/sfsturbo/tilexr/workspaces/f00813936/exp_pr297_sj64_v1/install_noprof \
  /mnt/sfsturbo/tilexr/workspaces/f00813936/exp_sj64_v2/install_noprof \
  /mnt/sfsturbo/tilexr/workspaces/f00813936/phase2a-ea1e0912/install; do
  if [ -f "$cand/include/tilexr/comm/api.h" ] && \
     [ -f "$cand/include/tilexr/comm/udma/device/api.h" ] && \
     [ -f "$cand/lib64/libtile-comm.so" ]; then
    TILEXR_PREFIX="$cand"
    break
  fi
done
if [ -z "$TILEXR_PREFIX" ]; then
  for lib in $(find /mnt/sfsturbo/tilexr -maxdepth 6 -name 'libtile-comm.so' 2>/dev/null); do
    p1=$(dirname "$lib")
    p2=$(dirname "$p1")
    for c in "$p1" "$p2"; do
      if [ -f "$c/include/tilexr/comm/api.h" ] && [ -f "$c/include/tilexr/comm/udma/device/api.h" ]; then
        TILEXR_PREFIX="$c"
        break 2
      fi
    done
  done
fi
if [ -z "$TILEXR_PREFIX" ]; then
  echo "TILEXR_PREFIX_NOT_FOUND" >&2
  exit 5
fi
export TILEXR_PREFIX
export TILEXR_INCLUDE_DIR="$TILEXR_PREFIX/include"
export TILEXR_LIBRARY_DIR="$TILEXR_PREFIX/lib64"
[ -f "$TILEXR_LIBRARY_DIR/libtile-comm.so" ] || export TILEXR_LIBRARY_DIR="$TILEXR_PREFIX"

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/d00943142/pycache"

echo "===ENV=== host=$(hostname) CANN=${ASCEND_HOME_PATH} TILEXR=${TILEXR_PREFIX}"
echo "===BUILD_START==="
bash "$SRC_DIR/tests/megamoe_pooled/run_full5_distributed.sh" build "$BUILD_DIR"
echo "===BUILD_OK==="

run_case() {
  local label="$1"
  local dom="$2"
  local bs="$3"
  local le="$4"
  local gopt="$5"
  local ver="$6"
  local prof="$7"
  local ldir="$LOG_ROOT/${label}"
  rm -rf "$ldir"
  mkdir -p "$ldir"
  echo ""
  echo ">>> CASE ${label} (BS=${bs} L=${le} F=1 gmm_opt=${gopt} verify=${ver} profile=${prof})"
  python3 "$SRC_DIR/tests/megamoe_pooled/run_full5_distributed.py" \
    --nnodes 1 --node-rank 0 --local-ranks 8 --domain "$dom" \
    --build-dir "$BUILD_DIR" --log-dir "$ldir" \
    --tokens "$bs" --local-experts "$le" --topk 6 --shared 1 \
    --verify "$ver" --warmup 5 --iterations 25 \
    --clock-align 1 --cold-l2 1 --profile "$prof" \
    --gmm-opt "$gopt" --timeout 180 \
    > "$ldir/launcher.log" 2>&1
  # Print compact summary lines from rank_0.log and launcher.log
  grep -E "VERIFY|PASS|FAIL|BENCH|slowest|mean_us|p50|Pool [DWGSC]|D->G|Compute span|G->C|C net|C reduce|total_wall|WALL|SUMMARY|CLUSTER" "$ldir/rank_0.log" "$ldir/launcher.log" 2>/dev/null | head -n 45 || true
}

# Interleaved A/B for BS=1024 L=6 F=1 (A1 -> B1 -> A2 -> B2) + profile on A1/B1
run_case "BS1024_L6_Base_A1" 0 1024 6 737  1 1
run_case "BS1024_L6_Auto_B1" 1 1024 6 2785 1 1
run_case "BS1024_L6_Base_A2" 2 1024 6 737  0 0
run_case "BS1024_L6_Auto_B2" 3 1024 6 2785 0 0

# BS=128 L=6 F=1 (single-block experts: tests B_e==1 -> W=NAK auto-bypass)
run_case "BS128_L6_Base_A1"  4 128  6 737  1 1
run_case "BS128_L6_Auto_B1"  5 128  6 2785 1 1

# BS=1024 L=12 F=1 (heavy 405 MiB WPool pressure, 4 blks/expert)
run_case "BS1024_L12_Base_A1" 6 1024 12 737  1 1
run_case "BS1024_L12_Auto_B1" 7 1024 12 2785 1 1

echo ""
echo "===AFTER_NPU==="
for d in 0 1 2 3 4 5 6 7; do
  p=$(npu-smi info -t proc-mem -i "$d" 2>&1 | grep -E "No process|Process id" | head -n 1)
  echo "w0_dev${d}: ${p}"
done
echo "===ALL_FULL5_AB_DONE==="
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def main() -> None:
    if not Path(KEY_PATH).is_file():
        fail(f"missing key: {KEY_PATH}", 2)
    tar_path = Path(__file__).resolve().parent / "auto_l2_src.tar.gz"
    if not tar_path.is_file():
        fail(f"missing tarball: {tar_path}", 2)

    dest_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"
    upload_cmd = (
        f"set -e; TMP={dest_dir}.tmp.$$; rm -rf \"$TMP\"; mkdir -p \"$TMP\"; "
        f"tar -xzf - -C \"$TMP\"; rm -rf {dest_dir}; mv \"$TMP\" {dest_dir}; "
        f"echo UPLOAD_OK"
    )
    r_up = subprocess.run(
        SSH_BASE + [upload_cmd],
        input=tar_path.read_bytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=90,
    )
    up_out = clean(r_up.stdout.decode("utf-8", errors="replace"))
    up_err = clean(r_up.stderr.decode("utf-8", errors="replace"))
    if r_up.returncode != 0 or "UPLOAD_OK" not in up_out:
        fail(f"upload failed rc={r_up.returncode} err={up_err[:1000]} out={up_out[-400:]}")

    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_full5_auto_l2.sh && bash /tmp/run_full5_auto_l2.sh"],
        input=REMOTE_SCRIPT.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=540,
    )
    out = clean(r_run.stdout.decode("utf-8", errors="replace"))
    err = clean(r_run.stderr.decode("utf-8", errors="replace"))
    if r_run.returncode != 0:
        fail(f"remote rc={r_run.returncode}\nSTDERR:\n{err[-1800:]}\nSTDOUT_TAIL:\n{out[-1500:]}")
    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]
    print(out[:60000])


if __name__ == "__main__":
    main()
