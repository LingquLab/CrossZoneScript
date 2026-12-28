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

OVERLAY_TAR = Path(__file__).resolve().parent / "ring_dyn_overlay.tar.gz"

REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
JOB="ma-job-f3a20d18-0add-4d70-a453-35ef24717764"
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_ring_dyn"
LOG_ROOT="/tmp/tilexr/d00943142/ep64_ring_dyn_30350"
KEEPALIVE_SCRIPT="/tmp/tilexr/l00826879/train_keepalive.py"
TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/f00813936/exp_pr297_sj64_v1/install_noprof"
SSH_PEER="ssh -i /root/.ssh/id_rsa -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222"

rm -rf "$LOG_ROOT"
mkdir -p "$LOG_ROOT"

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/d00943142/pycache"
export TILEXR_PREFIX

MASTER_IP=$(hostname -i | awk '{print $1}')
echo "===ENV=== host=$(hostname) MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH} BIN=${BIN_DIR}"

echo "===BUILD_START==="
cd "${SRC_DIR}"
bash tests/megamoe_pooled/run_full5_distributed.sh build "${BIN_DIR}"
test -x "${BIN_DIR}/full5_distributed_host"
echo "===BUILD_OK==="

# 1. Verify zero non-keepalive workloads on worker-0..7 (wait up to 180s if busy)
waited=0
while true; do
  other=0
  for idx in 0 1 2 3 4 5 6 7; do
    if [ "$idx" = "0" ]; then
      cnt=$(npu-smi info 2>/dev/null | grep -E '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' | grep -cvE '\| python3[[:space:]]+\| 352' || true)
    else
      fqdn="${JOB}-worker-${idx}.${JOB}"
      cnt=$($SSH_PEER "root@${fqdn}" "ls ${BIN_DIR}/full5_distributed_host >/dev/null; npu-smi info 2>/dev/null | grep -E '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' | grep -cvE '\| python3[[:space:]]+\| 352' || true" </dev/null)
    fi
    if [ "$cnt" != "0" ]; then
      other=$((other + cnt))
      break
    fi
  done
  if [ "$other" = "0" ]; then
    echo "===NO_OTHER_WORKLOAD=== waited=${waited}s"
    break
  fi
  if [ "$waited" -ge 180 ]; then
    echo "OTHER_WORKLOAD_ACTIVE other=${other}" >&2
    exit 4
  fi
  sleep 15
  waited=$((waited + 15))
done

STOPPED_NODES=()
restore_keepalive() {
  if [ "${#STOPPED_NODES[@]}" -gt 0 ]; then
    echo ""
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

# 2. Stop ONLY train_keepalive.py across worker-0..7
for idx in 0 1 2 3 4 5 6 7; do
  STOPPED_NODES+=("$idx")
  if [ "$idx" = "0" ]; then
    pkill -f "^python3 ${KEEPALIVE_SCRIPT} " || true
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "pkill -f '^python3 ${KEEPALIVE_SCRIPT} ' || true" </dev/null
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
    echo "NPU_STILL_BUSY worker=${idx} busy=${busy}" >&2
    exit 5
  fi
done
echo "===ALL_64_NPUS_IDLE==="

# 3. Clean 64P timing + 96-core 5-pool profile
run_ep64_clean() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local ver="$4"
  local ldir="${LOG_ROOT}/clean_${label}"
  mkdir -p "$ldir"
  echo ""
  echo ">>> CLEAN ${label} (EP64 BS=1024 L=6 F=1 gmm_opt=${gopt} verify=${ver})"
  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=/tmp/tilexr/d00943142/pycache; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done
  python3 "${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py" \
    --nnodes 8 --node-rank 0 --local-ranks 8 \
    --master-addr "${MASTER_IP}" --master-port 29700 --domain "${dom}" \
    --build-dir "${BIN_DIR}" --log-dir "${ldir}" \
    --tokens 1024 --local-experts 6 --topk 6 --shared 1 \
    --verify "${ver}" --warmup 5 --iterations 25 \
    --clock-align 1 --cold-l2 1 --profile 1 \
    --gmm-opt "${gopt}" --timeout 240 \
    > "${ldir}/launcher_n0.log" 2>&1 &
  pids+=("$!")
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "CLEAN_FAILED ${label}" >&2
    tail -n 30 "${ldir}/launcher_n0.log" >&2 || true
    local r0e=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1)
    if [ -n "$r0e" ]; then tail -n 30 "$r0e" >&2 || true; fi
    exit 6
  fi
  grep -E "FULL5_VERIFY|FULL5_BENCH_SUMMARY" "${ldir}/launcher_n0.log" 2>/dev/null || true
  local r0=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1)
  if [ -n "$r0" ]; then
    grep -A 5 "Slowest rank=" "$r0" 2>/dev/null | head -n 6 || true
    grep -m 1 "G Bubble Causes" "$r0" 2>/dev/null || true
    grep -m 1 "Pool W (16 AIV):" "$r0" 2>/dev/null || true
  fi
}

# 4. 64P msprof PMU capture on rank 0
run_ep64_pmu() {
  local label="$1"
  local metric="$2"
  local dom="$3"
  local gopt="$4"
  local pdir="${LOG_ROOT}/pmu_${label}_${metric}"
  local ldir="${LOG_ROOT}/pmulog_${label}_${metric}"
  mkdir -p "$pdir" "$ldir"
  local extra_flag=""
  if [ "$metric" = "L2Cache" ]; then extra_flag="--l2=on"; fi

  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=/tmp/tilexr/d00943142/pycache; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done

  local common_args="--binary ${BIN_DIR}/full5_distributed.o --nnodes 8 --node-rank 0 --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --tokens 1024 --tmax 0 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 --block-slots 0 --route balanced --ng 32 --nw 16 --nd 16 --ns 16 --nc 16 --intra-node auto --qp-ports auto --batch-metadata auto --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-mode each --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --timeout 240"

  for lr in 1 2 3 4 5 6 7; do
    "${BIN_DIR}/full5_distributed_host" ${common_args} --local-rank "${lr}" --device-id "${lr}" > "${ldir}/rank_${lr}.log" 2>&1 &
    pids+=("$!")
  done

  msprof --output="${pdir}" --aic-metrics="${metric}" ${extra_flag} \
    --application="${BIN_DIR}/full5_distributed_host ${common_args} --local-rank 0 --device-id 0" \
    > "${ldir}/msprof_r0.log" 2>&1 &
  pids+=("$!")

  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "PMU_FAILED ${label}_${metric}" >&2
    tail -n 30 "${ldir}/msprof_r0.log" "${ldir}/rank_1.log" >&2 || true
    exit 7
  fi
}

run_ep64_clean "Base_737"          0  737   0
run_ep64_clean "WRing2_Dyn_10753"  1  10753 1
run_ep64_clean "WRing2_DynH_10785" 2  10785 1
run_ep64_clean "WRing3_Dyn_18945"  3  18945 1
run_ep64_clean "WRing3_DynH_18977" 4  18977 0

echo ""
echo "===COLLECTING_64P_MSPROF_PMU==="
run_ep64_pmu "Base_737"          L2Cache 10 737
run_ep64_pmu "Base_737"          Memory  11 737
run_ep64_pmu "WRing2_Dyn_10753"  L2Cache 12 10753
run_ep64_pmu "WRing2_Dyn_10753"  Memory  13 10753
run_ep64_pmu "WRing2_DynH_10785" L2Cache 14 10785
run_ep64_pmu "WRing2_DynH_10785" Memory  15 10785
run_ep64_pmu "WRing3_Dyn_18945"  L2Cache 16 18945
run_ep64_pmu "WRing3_Dyn_18945"  Memory  17 18945
run_ep64_pmu "WRing3_DynH_18977" L2Cache 18 18977
run_ep64_pmu "WRing3_DynH_18977" Memory  19 18977

echo ""
echo "===PARSE_64P_PMU==="
python3 - "$LOG_ROOT" <<'PY'
import csv, glob, os, sys

root = sys.argv[1]
CONFIGS = [
    "Base_737",
    "WRing2_Dyn_10753",
    "WRing2_DynH_10785",
    "WRing3_Dyn_18945",
    "WRing3_DynH_18977",
]

def pf(v):
    if v is None: return None
    s = str(v).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"): return None
    try: return float(s)
    except ValueError: return None

def load_full5_rows(sub):
    files = sorted(glob.glob(os.path.join(root, sub, "**", "op_summary_*.csv"), recursive=True))
    if not files:
        return [], []
    with open(files[0], newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        cols = r.fieldnames or []
        all_rows = list(r)
        rows = [x for x in all_rows if "full5" in (x.get("Op Name", "") or "").lower()]
        return cols, rows

def avg_col(rows, col):
    vs = [pf(x.get(col)) for x in rows]
    vs = [v for v in vs if v is not None]
    return sum(vs) / len(vs) if vs else None

print("\n--- 64P Rank0 L2Cache PMU (mean over last 3 measured iters; AIC = 100% pure GMM, AIV = D+W+S+C) ---")
print(f"  {'Config':<18s} | {'Rows':>4s} | {'Dur_us':>7s} | {'AIC_Hit%':>8s} | {'AIC_Hit':>8s} | {'AIC_Miss':>8s} | {'AIC_Vic':>8s} | {'AIC_W_Hit':>9s} | {'AIC_W_Vic':>9s} | {'AIV_Hit%':>8s} | {'AIV_W_Hit':>9s} | {'AIV_W_Vic':>9s}")
for cfg in CONFIGS:
    cols, rows = load_full5_rows(f"pmu_{cfg}_L2Cache")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)") or 0.0
    arh = avg_col(meas, "aic_read_local_l2_hit") or 0.0
    arm = avg_col(meas, "aic_read_local_l2_miss") or 0.0
    arv = avg_col(meas, "aic_read_local_l2_victim") or 0.0
    awh = avg_col(meas, "aic_write_local_l2_hit") or 0.0
    awv = avg_col(meas, "aic_write_local_l2_victim") or 0.0
    vrh = avg_col(meas, "aiv_read_local_l2_hit") or 0.0
    vrm = avg_col(meas, "aiv_read_local_l2_miss") or 0.0
    vrv = avg_col(meas, "aiv_read_local_l2_victim") or 0.0
    vwh = avg_col(meas, "aiv_write_local_l2_hit") or 0.0
    vwv = avg_col(meas, "aiv_write_local_l2_victim") or 0.0
    ahr = 100.0 * arh / (arh + arm + arv) if (arh + arm + arv) > 0 else 0.0
    vhr = 100.0 * vrh / (vrh + vrm + vrv) if (vrh + vrm + vrv) > 0 else 0.0
    print(f"  {cfg:<18s} | {len(rows):4d} | {dur:7.1f} | {ahr:7.2f}% | {arh/1e6:7.2f}M | {arm/1e3:7.1f}K | {arv/1e6:7.2f}M | {awh/1e3:8.1f}K | {awv/1e3:8.1f}K | {vhr:7.2f}% | {vwh/1e3:8.1f}K | {vwv/1e3:8.1f}K")

print("\n--- 64P Rank0 Memory/Bandwidth PMU (mean over last 3 measured iters; Whole-chip = AIC*32, AIV*64) ---")
print(f"  {'Config':<18s} | {'Rows':>4s} | {'Dur_us':>7s} | {'AIC_R(GB/s)':>11s} | {'AIC_W(GB/s)':>11s} | {'AIC_L1R':>9s} | {'AIV_R(GB/s)':>11s} | {'AIV_W(GB/s)':>11s} | {'AIV_dur':>7s}")
for cfg in CONFIGS:
    cols, rows = load_full5_rows(f"pmu_{cfg}_Memory")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)") or 0.0
    ar = (avg_col(meas, "aic_main_mem_read_bw(GB/s)") or 0.0) * 32.0
    aw = (avg_col(meas, "aic_main_mem_write_bw(GB/s)") or 0.0) * 32.0
    al1r = (avg_col(meas, "aic_l1_read_bw(GB/s)") or 0.0) * 32.0
    vr = (avg_col(meas, "aiv_main_mem_read_bw(GB/s)") or 0.0) * 64.0
    vw = (avg_col(meas, "aiv_main_mem_write_bw(GB/s)") or 0.0) * 64.0
    vd = avg_col(meas, "aiv_time(us)") or 0.0
    print(f"  {cfg:<18s} | {len(rows):4d} | {dur:7.1f} | {ar:11.1f} | {aw:11.1f} | {al1r:9.1f} | {vr:11.1f} | {vw:11.1f} | {vd:7.1f}")
PY

echo "===EP64_RING_DYN_ALL_DONE==="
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
        SSH_BASE + ["tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/d00943142/repos/auto-l2-cache-a4ddef3"],
        input=OVERLAY_TAR.read_bytes(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if r_up.returncode != 0:
        fail(f"upload overlay rc={r_up.returncode}\nSTDERR:\n{r_up.stderr.decode('utf-8', errors='replace')[-1200:]}")

    r_run = subprocess.run(
        SSH_BASE + ["cat > /tmp/run_ep64_ring_dyn.sh && bash /tmp/run_ep64_ring_dyn.sh"],
        input=REMOTE_SCRIPT.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=840,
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
