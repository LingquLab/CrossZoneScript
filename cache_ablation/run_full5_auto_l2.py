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
JOB="ma-job-0e0c7038-6144-45b6-b1af-478cfc8052a6"
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"
LOCAL_BUILD="/tmp/tilexr/d00943142/full5_ep64_build"
NFS_BIN_DIR="${SRC_DIR}/bin_full5_ep64"
LOG_ROOT="/tmp/tilexr/d00943142/full5_ep64_logs"
KEEPALIVE_SCRIPT="/tmp/tilexr/l00826879/train_keepalive.py"
SSH_PEER="ssh -i /root/.ssh/id_rsa -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222"

mkdir -p "$LOCAL_BUILD" "$NFS_BIN_DIR" "$LOG_ROOT"

# 1. Auto-locate TileXR SDK & build ONCE on worker-0 local /tmp, then atomic-publish binaries to NFS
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
  echo "TILEXR_PREFIX_NOT_FOUND" >&2
  exit 5
fi
export TILEXR_PREFIX
export TILEXR_INCLUDE_DIR="$TILEXR_PREFIX/include"
export TILEXR_LIBRARY_DIR="$TILEXR_PREFIX/lib64"

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/d00943142/pycache"

MASTER_IP=$(hostname -i | awk '{print $1}')
echo "===ENV=== host=$(hostname) MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH} TILEXR=${TILEXR_PREFIX}"
echo "===BUILD_START==="
bash "$SRC_DIR/tests/megamoe_pooled/run_full5_distributed.sh" build "$LOCAL_BUILD"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
  cp "$LOCAL_BUILD/$f" "$NFS_BIN_DIR/${f}.tmp.$$"
  mv -f "$NFS_BIN_DIR/${f}.tmp.$$" "$NFS_BIN_DIR/$f"
done
echo "===BUILD_OK==="

# 2. Stop ONLY train_keepalive.py across worker-0..7 and guarantee full restore on EXIT
STOPPED_NODES=()
restore_keepalive() {
  if [ "${#STOPPED_NODES[@]}" -gt 0 ]; then
    echo "===RESTORING_KEEPALIVE=== nodes=${STOPPED_NODES[*]}"
    for idx in "${STOPPED_NODES[@]}"; do
      if [ "$idx" = "0" ]; then
        if [ -f "$KEEPALIVE_SCRIPT" ]; then
          for d in 0 1 2 3 4 5 6 7; do
            nohup python3 "$KEEPALIVE_SCRIPT" "$d" >/dev/null 2>&1 </dev/null &
          done
        fi
      else
        fqdn="${JOB}-worker-${idx}.${JOB}"
        $SSH_PEER "root@${fqdn}" "if [ -f ${KEEPALIVE_SCRIPT} ]; then for d in 0 1 2 3 4 5 6 7; do nohup python3 ${KEEPALIVE_SCRIPT} \$d >/dev/null 2>&1 </dev/null & done; fi" </dev/null || true
      fi
    done
    sleep 2
    echo "W0_KEEPALIVE_RESTORED=$(ps -eo args | grep -c "[p]ython3 ${KEEPALIVE_SCRIPT} " || true)"
  fi
}
trap restore_keepalive EXIT

echo "===STOP_KEEPALIVE_8NODES==="
for idx in 0 1 2 3 4 5 6 7; do
  STOPPED_NODES+=("$idx")
  if [ "$idx" = "0" ]; then
    pkill -f "^python3 ${KEEPALIVE_SCRIPT} " || true
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "pkill -f '^python3 ${KEEPALIVE_SCRIPT} ' || true; ls ${NFS_BIN_DIR} >/dev/null" </dev/null
  fi
done
sleep 2

# Verify ALL 64 NPUs across worker-0..7 are strictly idle (abort & restore if any OTHER process is found)
for idx in 0 1 2 3 4 5 6 7; do
  if [ "$idx" = "0" ]; then
    busy=$(npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true)
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    busy=$($SSH_PEER "root@${fqdn}" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" </dev/null)
  fi
  if [ "$busy" != "0" ]; then
    echo "OTHER_PROCESS_ON_WORKER idx=${idx} busy=${busy}" >&2
    exit 4
  fi
done
echo "===ALL_64_NPUS_IDLE==="

run_ep64_case() {
  local label="$1"
  local dom="$2"
  local bs="$3"
  local le="$4"
  local gopt="$5"
  local ver="$6"
  local prof="$7"
  local ldir="${LOG_ROOT}/${label}"
  rm -rf "$ldir"
  mkdir -p "$ldir"
  echo ""
  echo ">>> CASE ${label} (EP64 BS=${bs} L=${le} F=1 gmm_opt=${gopt} verify=${ver} profile=${prof})"

  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=/tmp/tilexr/d00943142/pycache; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${NFS_BIN_DIR} --log-dir ${ldir} --tokens ${bs} --local-experts ${le} --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile ${prof} --gmm-opt ${gopt} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done

  python3 "${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py" \
    --nnodes 8 --node-rank 0 --local-ranks 8 \
    --master-addr "${MASTER_IP}" --master-port 29700 --domain "${dom}" \
    --build-dir "${NFS_BIN_DIR}" --log-dir "${ldir}" \
    --tokens "${bs}" --local-experts "${le}" --topk 6 --shared 1 \
    --verify "${ver}" --warmup 5 --iterations 25 \
    --clock-align 1 --cold-l2 1 --profile "${prof}" \
    --gmm-opt "${gopt}" --timeout 240 \
    > "${ldir}/launcher_n0.log" 2>&1 &
  pids+=("$!")

  local fail=0
  for p in "${pids[@]}"; do
    if ! wait "$p"; then
      fail=1
    fi
  done
  if [ "$fail" != "0" ]; then
    echo "CASE_FAILED ${label}" >&2
    tail -n 40 "${ldir}/launcher_n0.log" "${ldir}/rank_0.log" 2>/dev/null >&2 || true
    exit 6
  fi

  grep -E "VERIFY|PASS|FAIL|slowest|mean_us|p50|p95|Pool [DWGSC]|D->G|Compute span|G->C|C net|C reduce|total_wall|BENCH|CLUSTER|\[PROFILE|FULL5|TILEXR-PORTS" "${ldir}/rank_0.log" "${ldir}/launcher_n0.log" 2>/dev/null | head -n 55 || true
}

# 3. Interleaved EP64 A/B for BS=1024, E=384 (L=6), TopK=6, F=1 (A1 -> B1 -> A2 -> B2)
run_ep64_case "EP64_BS1024_Base_A1" 0 1024 6 737  1 1
run_ep64_case "EP64_BS1024_Auto_B1" 1 1024 6 2785 1 1
run_ep64_case "EP64_BS1024_Base_A2" 2 1024 6 737  0 0
run_ep64_case "EP64_BS1024_Auto_B2" 3 1024 6 2785 0 0

# 4. EP64 small-BS Decode: BS=128, E=384 (L=6), TopK=6, F=1 (single-block experts -> B_e=1 W=NAK)
run_ep64_case "EP64_BS128_Base_A1"  4 128  6 737  1 1
run_ep64_case "EP64_BS128_Auto_B1"  5 128  6 2785 1 1

echo ""
echo "===ALL_EP64_AB_DONE==="
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def main() -> None:
    if not Path(KEY_PATH).is_file():
        fail(f"missing key: {KEY_PATH}", 2)
    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_full5_ep64.sh && bash /tmp/run_full5_ep64.sh"],
        input=REMOTE_SCRIPT.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=720,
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
