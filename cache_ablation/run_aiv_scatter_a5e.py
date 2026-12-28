#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KEY_PATH = str(Path.home() / ".ssh" / "public_huabei3_fp8.pem")
HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "30350"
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

OVERLAY_TAR = Path(__file__).resolve().parent / "aiv_scatter_overlay.tar.gz"

REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/cache-ablation-a4ddef3"
BUILD_DIR="/tmp/tilexr/d00943142/aiv_scatter_a5e"
KEEPALIVE_SCRIPT="/tmp/tilexr/l00826879/train_keepalive.py"
DEV=0

mkdir -p "$BUILD_DIR"
set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
echo "===ENV=== host=$(hostname) dev=${DEV} CANN=${ASCEND_HOME_PATH}"

# 1. Check dev 0 has no non-keepalive workload
other=$(npu-smi info 2>/dev/null | grep -E "\| ${DEV}[[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|" | grep -cvE '\| python3[[:space:]]+\| 352' || true)
if [ "$other" != "0" ]; then
  echo "DEV0_OTHER_WORKLOAD other=${other}" >&2
  exit 4
fi

# 2. Compile 3 single-card binaries on local /tmp (takes ~35s)
echo "===COMPILE_START==="
cd "$SRC_DIR"
KFLAGS=(
  -O2 --npu-arch=dav-3510 --cce-aicore-only
  -mllvm -enable-hiipu-vf-loop-unroll
  -mllvm -cce-aicore-dcpreload-args=false
  -Wno-deprecated-declarations -std=c++20
  -DMEGAMOE_CACHE_ABLATION=1
  -Ideep_gemm/include
  -I"${ASCEND_HOME_PATH}/aarch64-linux/asc/include/adv_api"
)
HFLAGS=(
  -std=c++20 -O2 -Wall -Wextra
  -Ideep_gemm/include
  -I"${ASCEND_HOME_PATH}/include"
  -L"${ASCEND_HOME_PATH}/lib64"
  -Wl,-rpath,"${ASCEND_HOME_PATH}/lib64"
  -lascendcl
)

bisheng "${KFLAGS[@]}" -c tests/megamoe_pooled/cache_ablation_npu.asc -o "${BUILD_DIR}/cache_ablation_npu.o" &
p1=$!
bisheng "${KFLAGS[@]}" -c tests/megamoe_pooled/gs_cache_ablation_npu.asc -o "${BUILD_DIR}/gs_cache_ablation_npu.o" &
p2=$!
bisheng "${KFLAGS[@]}" -c tests/megamoe_pooled/wgs_cache_ablation_npu.asc -o "${BUILD_DIR}/wgs_cache_ablation_npu.o" &
p3=$!
g++ "${HFLAGS[@]}" tests/megamoe_pooled/cache_ablation_npu_host.cpp -o "${BUILD_DIR}/cache_ablation_npu_host" &
p4=$!
g++ "${HFLAGS[@]}" tests/megamoe_pooled/gs_cache_ablation_npu_host.cpp -o "${BUILD_DIR}/gs_cache_ablation_npu_host" &
p5=$!
g++ "${HFLAGS[@]}" tests/megamoe_pooled/wgs_cache_ablation_npu_host.cpp -o "${BUILD_DIR}/wgs_cache_ablation_npu_host" &
p6=$!
wait "$p1" "$p2" "$p3" "$p4" "$p5" "$p6"
echo "===COMPILE_OK==="

# 3. Stop ONLY dev 0 keepalive and guarantee restore on exit
STOPPED_KA=0
restore_ka() {
  if [ "$STOPPED_KA" = "1" ] && [ -f "$KEEPALIVE_SCRIPT" ]; then
    nohup python3 "$KEEPALIVE_SCRIPT" "$DEV" >/dev/null 2>&1 </dev/null &
    sleep 1
    echo "===KEEPALIVE_DEV0_RESTORED=== $(ps -eo args | grep -c "[p]ython3 ${KEEPALIVE_SCRIPT} ${DEV}$" || true)"
  fi
}
trap restore_ka EXIT

if pgrep -f "^python3 ${KEEPALIVE_SCRIPT} ${DEV}$" >/dev/null 2>&1; then
  pkill -f "^python3 ${KEEPALIVE_SCRIPT} ${DEV}$" || true
  STOPPED_KA=1
  sleep 2
fi
busy=$(npu-smi info 2>/dev/null | grep -cE "\| ${DEV}[[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|" || true)
if [ "$busy" != "0" ]; then
  echo "DEV0_STILL_BUSY busy=${busy}" >&2
  exit 5
fi
echo "===DEV0_IDLE==="

echo ""
echo "================ [A] Standalone W + S + G on a5-e (CANN 9.2.2) ================"
for lay in orig half01 scatter linear; do
  echo "--- W-only AIV_LAYOUT=${lay} ---"
  AIV_LAYOUT="${lay}" CASE_FILTER="W2,W3" "${BUILD_DIR}/cache_ablation_npu_host" "${BUILD_DIR}/cache_ablation_npu.o" "${DEV}" 10 30 | grep -E "^\s+W[0-9]"
done

for lay in orig dual1 half01 scatter; do
  echo "--- S-only AIV_LAYOUT=${lay} ---"
  AIV_LAYOUT="${lay}" CASE_FILTER="S3,S6" "${BUILD_DIR}/cache_ablation_npu_host" "${BUILD_DIR}/cache_ablation_npu.o" "${DEV}" 10 30 | grep -E "^\s+S[0-9]"
done

echo "--- G-only (32 AIC + 1 AIV Disp) ---"
AIV_LAYOUT="orig" CASE_FILTER="G1,G2,G6,G7" "${BUILD_DIR}/cache_ablation_npu_host" "${BUILD_DIR}/cache_ablation_npu.o" "${DEV}" 10 30 | grep -E "^\s+G[0-9]"

echo ""
echo "================ [B] Concurrent G+S on a5-e (CANN 9.2.2) ================"
echo "  Layout  | ID    | Config                                                | Cyc_p50 | Acl_p50 | Cyc_p95 |  G1_tl |  G2_tl | G2_wtS |  S_act |  S_wtG | S_slc | Ver"
for lay in orig half01 scatter linear; do
  AIV_LAYOUT="${lay}" CASE_FILTER="GS-2a,GS-2b,GS-3a" "${BUILD_DIR}/gs_cache_ablation_npu_host" "${BUILD_DIR}/gs_cache_ablation_npu.o" "${DEV}" 10 30 0 | grep -E "^\s+GS-" | sed "s/^/  ${lay} |/"
done

echo ""
echo "================ [C] Concurrent W+G+S on a5-e (CANN 9.2.2) ================"
echo "  Layout  | ID     | Config                                                         | Cyc_p50 | Acl_p50 | W_wall |  G1_tl |  G2_tl | G_idle | G2_wtS |  S_act | Ver"
for lay in orig half01 scatter linear; do
  AIV_LAYOUT="${lay}" CASE_FILTER="WGS-1,WGS-5,WGS-7" "${BUILD_DIR}/wgs_cache_ablation_npu_host" "${BUILD_DIR}/wgs_cache_ablation_npu.o" "${DEV}" 10 30 0 | grep -E "^\s+WGS-" | sed "s/^/  ${lay} |/"
done

echo "===AIV_SCATTER_DONE==="
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def main() -> None:
    if not Path(KEY_PATH).is_file():
        fail(f"missing key: {KEY_PATH}", 2)
    if not OVERLAY_TAR.is_file():
        fail(f"missing overlay: {OVERLAY_TAR}", 2)

    r_up = subprocess.run(
        SSH_BASE + ["tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/d00943142/repos/cache-ablation-a4ddef3"],
        input=OVERLAY_TAR.read_bytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if r_up.returncode != 0:
        fail(f"upload overlay rc={r_up.returncode}\nSTDERR:\n{r_up.stderr.decode('utf-8', errors='replace')[-1200:]}")

    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_aiv_scatter_a5e.sh && bash /tmp/run_aiv_scatter_a5e.sh"],
        input=REMOTE_SCRIPT.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=360,
    )
    out = clean(r_run.stdout.decode("utf-8", errors="replace"))
    err = clean(r_run.stderr.decode("utf-8", errors="replace"))
    if r_run.returncode != 0:
        fail(f"remote rc={r_run.returncode}\nSTDERR:\n{err[-1800:]}\nSTDOUT_TAIL:\n{out[-1800:]}")
    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]
    print(out[:60000])


if __name__ == "__main__":
    main()
