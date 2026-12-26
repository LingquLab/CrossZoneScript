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
LOCAL_BUILD="/tmp/tilexr/d00943142/full5_ep64_build_v2"
NFS_BIN_DIR="${SRC_DIR}/bin_full5_ep64_v2"
LOG_ROOT="/tmp/tilexr/d00943142/full5_ep64_logs_v2"
KEEPALIVE_SCRIPT="/tmp/tilexr/l00826879/train_keepalive.py"
SSH_PEER="ssh -i /root/.ssh/id_rsa -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222"

mkdir -p "$LOCAL_BUILD" "$NFS_BIN_DIR" "$LOG_ROOT"

TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/f00813936/exp_pr297_sj64_v1/install_noprof"
export TILEXR_PREFIX
export TILEXR_INCLUDE_DIR="$TILEXR_PREFIX/include"
export TILEXR_LIBRARY_DIR="$TILEXR_PREFIX/lib64"

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/d00943142/pycache"

MASTER_IP=$(hostname -i | awk '{print $1}')
echo "===ENV=== host=$(hostname) MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH}"
echo "===BUILD_START==="
bash "$SRC_DIR/tests/megamoe_pooled/run_full5_distributed.sh" build "$LOCAL_BUILD"
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
  cp "$LOCAL_BUILD/$f" "$NFS_BIN_DIR/${f}.tmp.$$"
  mv -f "$NFS_BIN_DIR/${f}.tmp.$$" "$NFS_BIN_DIR/$f"
done
echo "===BUILD_OK==="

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
  local gopt="$3"
  local ver="$4"
  local prof="$5"
  local ldir="${LOG_ROOT}/${label}"
  rm -rf "$ldir"
  mkdir -p "$ldir"
  echo ""
  echo ">>> CASE ${label} (EP64 BS=1024 L=6 F=1 gmm_opt=${gopt} verify=${ver} profile=${prof})"

  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=/tmp/tilexr/d00943142/pycache; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${NFS_BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile ${prof} --gmm-opt ${gopt} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done

  python3 "${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py" \
    --nnodes 8 --node-rank 0 --local-ranks 8 \
    --master-addr "${MASTER_IP}" --master-port 29700 --domain "${dom}" \
    --build-dir "${NFS_BIN_DIR}" --log-dir "${ldir}" \
    --tokens 1024 --local-experts 6 --topk 6 --shared 1 \
    --verify "${ver}" --warmup 5 --iterations 25 \
    --clock-align 1 --cold-l2 1 --profile "${prof}" \
    --gmm-opt "${gopt}" --timeout 240 \
    > "${ldir}/launcher_n0.log" 2>&1 &
  pids+=("$!")

  local fail=0
  for p in "${pids[@]}"; do
    if ! wait "$p"; then fail=1; fi
  done
  if [ "$fail" != "0" ]; then
    echo "CASE_FAILED ${label}" >&2
    tail -n 30 "${ldir}/launcher_n0.log" 2>/dev/null >&2 || true
    exit 6
  fi

  grep -E "FULL5_VERIFY|FULL5_BENCH_SUMMARY" "${ldir}/launcher_n0.log" 2>/dev/null || true
  if [ "$prof" = "1" ]; then
    local r0=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1)
    if [ -n "$r0" ]; then
      grep -A 5 "Slowest rank=" "$r0" 2>/dev/null | head -n 6 || true
    fi
  fi
}

# Interleaved EP64 BS=1024 L=6 F=1 balanced:
#   737  = Baseline (WP=FV, Z=FV, dyn=0)
#   2785 = Auto_v2  (WP=FV paced-aware, Z=NAC, dyn=1)
#   6881 = Auto_v3  (WP=FV paced-aware, Z=FV,  dyn=1)
run_ep64_case "R1_Base_737"     0 737  1 1
run_ep64_case "R1_AutoV2_2785"  1 2785 1 1
run_ep64_case "R1_AutoV3_6881"  2 6881 1 1
run_ep64_case "R2_Base_737"     3 737  0 0
run_ep64_case "R2_AutoV2_2785"  4 2785 0 0
run_ep64_case "R2_AutoV3_6881"  5 6881 0 0

echo ""
echo "===ALL_EP64_V2_DONE==="
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def main() -> None:
    if not Path(KEY_PATH).is_file():
        fail(f"missing key: {KEY_PATH}", 2)
    ov_path = Path(__file__).resolve().parent / "auto_l2_v2_ov.tar.gz"
    if not ov_path.is_file():
        fail(f"missing overlay: {ov_path}", 2)

    dest_dir = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"
    r_up = subprocess.run(
        SSH_BASE + [f"set -e; test -d {dest_dir}; tar -xzf - -C {dest_dir}; echo OV_OK"],
        input=ov_path.read_bytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if r_up.returncode != 0 or b"OV_OK" not in r_up.stdout:
        fail(f"overlay upload failed rc={r_up.returncode} err={r_up.stderr.decode('utf-8','replace')[:600]}")

    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_full5_ep64_v2.sh && bash /tmp/run_full5_ep64_v2.sh"],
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
