#!/usr/bin/env python3
"""Deploy DeepGEMM-Ascend opt123 to a ModelArts 8-node (64P) a5-e cluster and run end-to-end A/B + msprof PMU."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

REMOTE_SCRIPT_TMPL = r"""#!/usr/bin/env bash
set -euo pipefail
JOB="__JOB_NAME__"
WIN_USER="__WIN_USER__"
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-opt123-8235b7f"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_opt123"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_opt123"
SSH_PEER="ssh -i /root/.ssh/id_rsa -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222"

rm -rf "$LOG_ROOT"
mkdir -p "$LOG_ROOT"

set +u
source /usr/local/Ascend/ascend-toolkit/set_env.sh
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/${WIN_USER}/${JOB}/pycache"
mkdir -p "$PYTHONPYCACHEPREFIX"

# Locate TileXR SDK on SFS Turbo
TILEXR_PREFIX=""
for cand in \
  "/mnt/sfsturbo/tilexr/workspaces/f00813936/exp_pr297_sj64_v1/install_noprof" \
  "/mnt/sfsturbo/tilexr/workspaces/d00943142/install_noprof" \
  "/mnt/sfsturbo/tilexr/shared/tilexr/install_noprof"; do
  if [ -f "${cand}/include/tilexr/comm/udma/device/api.h" ] && [ -f "${cand}/lib64/libtile-comm.so" ]; then
    TILEXR_PREFIX="$cand"
    break
  fi
done
if [ -z "$TILEXR_PREFIX" ]; then
  found=$(find /mnt/sfsturbo/tilexr -maxdepth 5 -path '*/include/tilexr/comm/udma/device/api.h' 2>/dev/null | head -n 1 || true)
  if [ -n "$found" ]; then
    TILEXR_PREFIX=$(dirname "$(dirname "$(dirname "$(dirname "$(dirname "$found")")")")")
  fi
fi
if [ -z "$TILEXR_PREFIX" ] || [ ! -f "${TILEXR_PREFIX}/lib64/libtile-comm.so" ]; then
  echo "TILEXR_SDK_NOT_FOUND" >&2
  exit 3
fi
export TILEXR_PREFIX

MASTER_IP=$(hostname -I | awk '{print $1}')
echo "===ENV=== host=$(hostname) MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH} TILEXR=${TILEXR_PREFIX}"
npu-smi info -t board -i 0 2>/dev/null | grep -E "Product Name|NPU Name|Chip Name|Chip Version|Firmware Version" || true

# 1. Verify all 64 NPUs across worker-0..7 are 100% idle (never touch/kill any process)
for idx in 0 1 2 3 4 5 6 7; do
  if [ "$idx" = "0" ]; then
    busy=$(npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true)
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    busy=$($SSH_PEER "root@${fqdn}" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" </dev/null)
  fi
  if [ "$busy" != "0" ]; then
    echo "NPU_BUSY worker=${idx} busy=${busy}" >&2
    exit 4
  fi
done
echo "===ALL_64_NPUS_IDLE==="

# 2. Build once on worker-0 only, then refresh NFS cache on worker-1..7
echo "===BUILD_START==="
cd "${SRC_DIR}"
bash tests/megamoe_pooled/run_full5_distributed.sh build "${BIN_DIR}"
test -x "${BIN_DIR}/full5_distributed_host"
test -f "${BIN_DIR}/full5_distributed.o"
test -f "${BIN_DIR}/full5_distributed_profiled.o"
for idx in 1 2 3 4 5 6 7; do
  fqdn="${JOB}-worker-${idx}.${JOB}"
  $SSH_PEER "root@${fqdn}" "ls -la ${BIN_DIR}/full5_distributed_host ${BIN_DIR}/full5_distributed.o ${BIN_DIR}/full5_distributed_profiled.o >/dev/null" </dev/null
done
echo "===BUILD_OK==="

# 3. Clean 64P timing + 96-core 5-pool profile
run_ep64_clean() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local ver="$4"
  local extra_py="$5"
  local ldir="${LOG_ROOT}/clean_${label}"
  mkdir -p "$ldir"
  echo ""
  echo ">>> CLEAN ${label} (gmm_opt=${gopt} verify=${ver} extra='${extra_py}')"
  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done
  python3 "${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py" \
    --nnodes 8 --node-rank 0 --local-ranks 8 \
    --master-addr "${MASTER_IP}" --master-port 29700 --domain "${dom}" \
    --build-dir "${BIN_DIR}" --log-dir "${ldir}" \
    --tokens 1024 --local-experts 6 --topk 6 --shared 1 \
    --verify "${ver}" --warmup 5 --iterations 25 \
    --clock-align 1 --cold-l2 1 --profile 1 \
    --gmm-opt "${gopt}" ${extra_py} --timeout 240 \
    > "${ldir}/launcher_n0.log" 2>&1 &
  pids+=("$!")
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "CLEAN_FAILED ${label}" >&2
    tail -n 30 "${ldir}/launcher_n0.log" >&2 || true
    local r0e=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
    if [ -n "$r0e" ]; then tail -n 30 "$r0e" >&2 || true; fi
    exit 6
  fi
  grep -E "FULL5_VERIFY|FULL5_BENCH_SUMMARY" "${ldir}/launcher_n0.log" 2>/dev/null || true
  local r0=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
  if [ -n "$r0" ]; then
    grep -A 5 "Slowest rank=" "$r0" 2>/dev/null | head -n 6 || true
    grep -m 1 "G Bubble Causes" "$r0" 2>/dev/null || true
    grep -m 1 "Pool W (16 AIV):" "$r0" 2>/dev/null || true
  fi
}

# 4. 64P Rank 0 msprof PMU capture
run_ep64_pmu() {
  local label="$1"
  local metric="$2"
  local dom="$3"
  local gopt="$4"
  local extra_py="$5"
  local extra_host="$6"
  local pdir="${LOG_ROOT}/pmu_${label}_${metric}"
  local ldir="${LOG_ROOT}/pmulog_${label}_${metric}"
  mkdir -p "$pdir" "$ldir"
  local extra_flag=""
  if [ "$metric" = "L2Cache" ]; then extra_flag="--l2=on"; fi

  local pids=()
  for idx in 1 2 3 4 5 6 7; do
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${idx} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${idx}.log 2>&1" </dev/null &
    pids+=("$!")
  done

  local common_args="--binary ${BIN_DIR}/full5_distributed.o --nnodes 8 --node-rank 0 --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --tokens 1024 --tmax 0 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 --block-slots 0 --route balanced --ng 32 --nw 16 --ns 16 ${extra_host} --intra-node auto --qp-ports auto --batch-metadata auto --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-mode each --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --timeout 240"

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
    tail -n 25 "${ldir}/msprof_r0.log" "${ldir}/rank_1.log" >&2 || true
    exit 7
  fi
}

S32_PY="--split32 1 --combine-intra mesh"
S32_HOST="--nd 32 --nc 0 --split32 1 --send-order out_fm_first --rank-cq 0 --combine-intra mesh"
F5_PY="--split32 0"
F5_HOST="--nd 16 --nc 16"

# Mode A: Latest trunk fastest 64P mode (--split32 1 --combine-intra mesh)
run_ep64_clean "S32_Base_737"     0  737     0 "$S32_PY"
run_ep64_clean "S32_Opt1_Ring2"   1  8705    1 "$S32_PY"
run_ep64_clean "S32_Opt12_GuDrop" 2  41473   1 "$S32_PY"
run_ep64_clean "S32_Opt123_KeepZ" 3  2007553 1 "$S32_PY"
run_ep64_clean "S32_Opt123_AutoZ" 4  2009601 1 "$S32_PY"

# Mode B: Classic 5-pool (16W+16D+16S+16C, --split32 0)
run_ep64_clean "F5_Base_737"      5  737     0 "$F5_PY"
run_ep64_clean "F5_Opt123_KeepZ"  6  2007553 1 "$F5_PY"
run_ep64_clean "F5_Opt123_AutoZ"  7  2009601 0 "$F5_PY"

echo ""
echo "===COLLECTING_64P_MSPROF_PMU==="
run_ep64_pmu "S32_Base_737"     L2Cache 10 737     "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Base_737"     Memory  11 737     "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_KeepZ" L2Cache 12 2007553 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_KeepZ" Memory  13 2007553 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_AutoZ" L2Cache 14 2009601 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_AutoZ" Memory  15 2009601 "$S32_PY" "$S32_HOST"
run_ep64_pmu "F5_Base_737"      L2Cache 16 737     "$F5_PY"  "$F5_HOST"
run_ep64_pmu "F5_Base_737"      Memory  17 737     "$F5_PY"  "$F5_HOST"
run_ep64_pmu "F5_Opt123_AutoZ"  L2Cache 18 2009601 "$F5_PY"  "$F5_HOST"
run_ep64_pmu "F5_Opt123_AutoZ"  Memory  19 2009601 "$F5_PY"  "$F5_HOST"

echo ""
echo "===PARSE_64P_PMU==="
python3 - "$LOG_ROOT" <<'PY'
import csv, glob, os, sys

root = sys.argv[1]
CONFIGS = [
    "S32_Base_737",
    "S32_Opt123_KeepZ",
    "S32_Opt123_AutoZ",
    "F5_Base_737",
    "F5_Opt123_AutoZ",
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
        return []
    with open(files[0], newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        return [x for x in r if "full5" in (x.get("Op Name", "") or "").lower()]

def avg_col(rows, col):
    vs = [pf(x.get(col)) for x in rows]
    vs = [v for v in vs if v is not None]
    return sum(vs) / len(vs) if vs else 0.0

print("L2Cache PMU (Rank0 mean last 3 iters):")
print(f"  {'Config':<17s} | {'Dur':>6s} | {'AIC_Hit%':>8s} | {'AIC_RHit':>8s} | {'AIC_RVic':>8s} | {'AIC_WVic':>8s} | {'AIV_Hit%':>8s} | {'AIV_RHit':>8s} | {'AIV_WHit':>8s} | {'AIV_WVic':>8s}")
for cfg in CONFIGS:
    rows = load_full5_rows(f"pmu_{cfg}_L2Cache")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)")
    arh = avg_col(meas, "aic_read_local_l2_hit")
    arm = avg_col(meas, "aic_read_local_l2_miss")
    arv = avg_col(meas, "aic_read_local_l2_victim")
    awv = avg_col(meas, "aic_write_local_l2_victim")
    vrh = avg_col(meas, "aiv_read_local_l2_hit")
    vrm = avg_col(meas, "aiv_read_local_l2_miss")
    vrv = avg_col(meas, "aiv_read_local_l2_victim")
    vwh = avg_col(meas, "aiv_write_local_l2_hit")
    vwv = avg_col(meas, "aiv_write_local_l2_victim")
    ahr = 100.0 * arh / (arh + arm + arv) if (arh + arm + arv) > 0 else 0.0
    vhr = 100.0 * vrh / (vrh + vrm + vrv) if (vrh + vrm + vrv) > 0 else 0.0
    print(f"  {cfg:<17s} | {dur:6.1f} | {ahr:7.2f}% | {arh/1e6:7.2f}M | {arv/1e6:7.2f}M | {awv/1e3:7.1f}K | {vhr:7.2f}% | {vrh/1e3:7.1f}K | {vwh/1e3:7.1f}K | {vwv/1e3:7.1f}K")

print("Memory PMU (Rank0 whole-chip GB/s = AIC*32, AIV*64):")
print(f"  {'Config':<17s} | {'Dur':>6s} | {'AIC_R':>7s} | {'AIC_W':>7s} | {'AIV_R':>7s} | {'AIV_W':>7s}")
for cfg in CONFIGS:
    rows = load_full5_rows(f"pmu_{cfg}_Memory")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)")
    ar = avg_col(meas, "aic_main_mem_read_bw(GB/s)") * 32.0
    aw = avg_col(meas, "aic_main_mem_write_bw(GB/s)") * 32.0
    vr = avg_col(meas, "aiv_main_mem_read_bw(GB/s)") * 64.0
    vw = avg_col(meas, "aiv_main_mem_write_bw(GB/s)") * 64.0
    print(f"  {cfg:<17s} | {dur:6.1f} | {ar:7.1f} | {aw:7.1f} | {vr:7.1f} | {vw:7.1f}")
PY

echo ""
echo "===AFTER_64P_NPU==="
busy_after=0
for idx in 0 1 2 3 4 5 6 7; do
  if [ "$idx" = "0" ]; then
    b=$(npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true)
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    b=$($SSH_PEER "root@${fqdn}" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" </dev/null)
  fi
  busy_after=$((busy_after + b))
done
echo "AFTER_BUSY_NPUS=${busy_after}"
echo "===DONE==="
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", required=True)
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--key-name", required=True)
    ap.add_argument("--user", required=True)
    args = ap.parse_args()

    key_path = Path.home() / ".ssh" / args.key_name
    if not key_path.exists():
        # Try with .pem suffix if omitted
        alt = Path.home() / ".ssh" / f"{args.key_name}.pem"
        if alt.exists():
            key_path = alt
    if not key_path.exists():
        raise FileNotFoundError(f"SSH key not found: {key_path}")

    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    ssh_bin = shutil.which("ssh") or "ssh"
    ssh_base = [
        ssh_bin, "-i", str(key_path),
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", f"UserKnownHostsFile={null_dev}",
        "-o", "ConnectTimeout=15",
        "-p", str(args.port),
        args.host,
    ]

    tar_path = Path(__file__).resolve().parent / "src_opt123.tar.gz"
    if not tar_path.exists():
        raise FileNotFoundError(f"Source tarball not found: {tar_path}")

    job_name = args.job_id if args.job_id.startswith("ma-job-") else f"ma-job-{args.job_id}"
    src_dir = f"/mnt/sfsturbo/tilexr/workspaces/{args.user}/repos/deepgemm-opt123-8235b7f"

    # 1. Stream source tarball over SSH stdin into staging dir and atomically swap
    upload_cmd = (
        f"set -euo pipefail; "
        f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{args.user}/repos; "
        f"stg={src_dir}.stage.$$; rm -rf \"$stg\"; mkdir -p \"$stg\"; "
        f"tar -xzf - -C \"$stg\"; "
        f"if [ -d {src_dir} ]; then mv {src_dir} {src_dir}.old.$$; fi; "
        f"mv \"$stg\" {src_dir}; "
        f"rm -rf {src_dir}.old.$$ || true; "
        f"echo UPLOAD_OK"
    )
    p = subprocess.run(ssh_base + [upload_cmd], input=tar_path.read_bytes(), capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(f"Upload failed rc={p.returncode}\n{p.stderr.decode(errors='replace')}\n")
        sys.exit(p.returncode)

    # 2. Stream remote benchmark script over SSH stdin and run
    script = (
        REMOTE_SCRIPT_TMPL
        .replace("__JOB_NAME__", job_name)
        .replace("__WIN_USER__", args.user)
    )
    p2 = subprocess.run(ssh_base + ["bash -s"], input=script.encode("utf-8"), capture_output=True)
    out = p2.stdout.decode(errors="replace")
    # Strip ModelArts banner before ===ENV===
    marker = "===ENV==="
    idx = out.find(marker)
    if idx != -1:
        out = out[idx:]
    sys.stdout.write(out)
    if p2.returncode != 0:
        sys.stderr.write(f"\nRemote run failed rc={p2.returncode}\n")
        sys.stderr.write(p2.stderr.decode(errors="replace")[-3000:])
        sys.exit(p2.returncode)


if __name__ == "__main__":
    main()
