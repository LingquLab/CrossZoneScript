#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KEY_PATH = str(Path.home() / ".ssh" / "public_huabei3_fp8.pem")
HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "31215"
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
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/cache-ablation-a4ddef3"
RUN_LOG="/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/gs_cache_ablation_a4ddef3.log"
mkdir -p "$(dirname "$RUN_LOG")"

# Find an idle worker (prefer one where ALL 8 NPUs are idle, fallback to any idle NPU)
TARGET_HOST=""
TARGET_DEV=""
for idx in 8 4 9 10 11 12 13 14 15 5 6 7 1 2 3 0; do
  h="ma-w${idx}"
  if ! grep -qE "^Host[[:space:]]+${h}([[:space:]]|$)" /root/.ssh/config 2>/dev/null; then
    continue
  fi
  busy_cnt=$(ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 "$h" \
    "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" 2>/dev/null || echo 99)
  if [ "$busy_cnt" = "0" ]; then
    TARGET_HOST="$h"
    TARGET_DEV="0"
    break
  fi
done

if [ -z "$TARGET_HOST" ]; then
  for idx in 8 4 9 10 11 12 13 14 15 5 6 7 1 2 3 0; do
    h="ma-w${idx}"
    if ! grep -qE "^Host[[:space:]]+${h}([[:space:]]|$)" /root/.ssh/config 2>/dev/null; then
      continue
    fi
    dev=$(ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 "$h" \
      "for d in 0 1 2 3 4 5 6 7; do if npu-smi info -t proc-mem -i \$d 2>&1 | grep -q 'No process in device'; then echo \$d; break; fi; done" 2>/dev/null || true)
    if [ -n "$dev" ]; then
      TARGET_HOST="$h"
      TARGET_DEV="$dev"
      break
    fi
  done
fi

if [ -z "$TARGET_HOST" ]; then
  echo "NO_IDLE_NPU_FOUND" >&2
  exit 3
fi

echo "===TARGET=== host=${TARGET_HOST} dev=${TARGET_DEV}"

ssh -o BatchMode=yes -o StrictHostKeyChecking=no "$TARGET_HOST" bash -s -- "$SRC_DIR" "$TARGET_DEV" "$RUN_LOG" <<'INNER'
set -euo pipefail
SRC_DIR="$1"
DEV="$2"
RUN_LOG="$3"
BUILD_DIR="/tmp/tilexr/d00943142/gs_cache_ablation"
mkdir -p "$BUILD_DIR"
ls "$SRC_DIR/tests/megamoe_pooled" >/dev/null
ls "$SRC_DIR/deep_gemm/include/deep_gemm/megamoe_pooled/swiglu" >/dev/null

if ! npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -q "No process in device"; then
  echo "TARGET_NPU_BECAME_BUSY dev=$DEV" >&2
  exit 4
fi

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts

echo "===COMPILE_START==="
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -DMEGAMOE_CACHE_ABLATION \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"${ASCEND_HOME_PATH}/aarch64-linux/asc/include/adv_api" \
  -c "$SRC_DIR/tests/megamoe_pooled/gs_cache_ablation_npu.asc" \
  -o "$BUILD_DIR/gs_cache_ablation_npu.rel.o"

ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD_DIR/gs_cache_ablation_npu.rel.o" \
  -o "$BUILD_DIR/gs_cache_ablation_npu.o"

g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"${ASCEND_HOME_PATH}/include" \
  "$SRC_DIR/tests/megamoe_pooled/gs_cache_ablation_npu_host.cpp" \
  -L"${ASCEND_HOME_PATH}/lib64" -lascendcl \
  -o "$BUILD_DIR/gs_cache_ablation_npu_host"
echo "===COMPILE_OK==="

"$BUILD_DIR/gs_cache_ablation_npu_host" "$BUILD_DIR/gs_cache_ablation_npu.o" "$DEV" 10 30 | tee "$RUN_LOG"

echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|Process id" | head -n 3 || true
INNER
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def main() -> None:
    if not Path(KEY_PATH).is_file():
        fail(f"missing key: {KEY_PATH}", 2)
    tar_path = Path(__file__).resolve().parent / "gs_overlay.tar.gz"
    if not tar_path.is_file():
        fail(f"missing tarball: {tar_path}", 2)

    dest_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/cache-ablation-a4ddef3"
    upload_cmd = (
        f"set -e; test -d {dest_dir}; tar -xzf - -C {dest_dir}; "
        f"ls -l {dest_dir}/tests/megamoe_pooled/gs_cache_ablation_npu.asc >/dev/null; "
        f"echo UPLOAD_OK"
    )
    r_up = subprocess.run(
        SSH_BASE + [upload_cmd],
        input=tar_path.read_bytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    up_out = clean(r_up.stdout.decode("utf-8", errors="replace"))
    up_err = clean(r_up.stderr.decode("utf-8", errors="replace"))
    if r_up.returncode != 0 or "UPLOAD_OK" not in up_out:
        fail(f"upload failed rc={r_up.returncode} err={up_err[:1000]} out={up_out[-400:]}")

    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_gs_ablation.sh && bash /tmp/run_gs_ablation.sh"],
        input=REMOTE_SCRIPT.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out = clean(r_run.stdout.decode("utf-8", errors="replace"))
    err = clean(r_run.stderr.decode("utf-8", errors="replace"))
    if r_run.returncode != 0:
        fail(f"remote rc={r_run.returncode}\nSTDERR:\n{err[-1800:]}\nSTDOUT_TAIL:\n{out[-1200:]}")
    idx = out.find("===TARGET===")
    if idx >= 0:
        out = out[idx:]
    print(out[:60000])


if __name__ == "__main__":
    main()
