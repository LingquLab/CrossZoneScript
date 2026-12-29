#!/usr/bin/env python3
"""Deploy DeepGEMM-Ascend 7e29404 + Pool W sbsr/rd1K/rd2K to ModelArts 8-node (64P) and run E2E ablation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "modelarts"))

import modelarts_workers as mw  # noqa: E402

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(s: str) -> str:
    return CTRL_RE.sub("", s.replace("\r\n", "\n").replace("\r", "\n"))


def resolve_key(parsed: dict) -> Path:
    key_pair = parsed.get("key_pair")
    if not key_pair:
        raise RuntimeError("No key_pair found in job_text")
    home = Path.home()
    dirs = [home / ".ssh", home / "Downloads", home / "Desktop", home / "Documents"]
    found = mw.find_private_key(key_pair, [d for d in dirs if d.is_dir()])
    if found is None:
        raise RuntimeError(f"Private key matching {key_pair!r} not found")
    return found


REMOTE_SCRIPT_TMPL = r"""#!/usr/bin/env bash
set -euo pipefail
JOB="__JOB_NAME__"
WIN_USER="__WIN_USER__"
SKIP_BUILD="__SKIP_BUILD__"
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-v2-sbsr-7e29"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_sbsr"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_v2_sbsr"
SSH_PEER="ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=20 -o ServerAliveCountMax=15 -p 2222"

rm -rf "$LOG_ROOT"
mkdir -p "$LOG_ROOT"

ENV_SH=""
for cand in \
  /usr/local/Ascend/cann-9.2.2/set_env.sh \
  /usr/local/Ascend/ascend-toolkit/set_env.sh \
  /usr/local/Ascend/cann/set_env.sh; do
  if [ -f "$cand" ]; then
    ENV_SH="$cand"
    break
  fi
done
if [ -z "$ENV_SH" ]; then
  echo "CANN_SET_ENV_NOT_FOUND" >&2
  exit 2
fi
set +u
source "$ENV_SH"
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/${WIN_USER}/${JOB}/pycache"
export ASCEND_CACHE_PATH="/tmp/tilexr/${WIN_USER}/${JOB}/jit_cache"
mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_CACHE_PATH"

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

# 1. Build once on worker-0 (CPU-only, before pausing keepalive)
if [ "$SKIP_BUILD" != "1" ]; then
  echo "===BUILD_START==="
  cd "${SRC_DIR}"
  bash tests/megamoe_pooled/run_full5_distributed.sh build "${BIN_DIR}"
  echo "===BUILD_OK==="
else
  echo "===BUILD_SKIPPED_REUSING_BIN==="
fi
test -x "${BIN_DIR}/full5_distributed_host"
test -f "${BIN_DIR}/full5_distributed.o"
test -f "${BIN_DIR}/full5_distributed_profiled.o"

# 2. Verify ALL busy NPU processes across worker-0..7 are ONLY train_keepalive.py
KEEPALIVE_PAUSED=0
KEEPALIVE_CMDS_FILE="${LOG_ROOT}/keepalive_cmds.txt"

run_on_worker() {
  local idx="$1"
  local cmd="$2"
  if [ "$idx" = "0" ]; then
    bash -c "$cmd"
  else
    $SSH_PEER "root@${JOB}-worker-${idx}.${JOB}" "$cmd"
  fi
}

CHECK_FOREIGN_CMD='
pids=$(npu-smi info 2>/dev/null | awk "/\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|/{print \$4}" | sort -u)
for pid in $pids; do
  cmd=$(tr "\0" " " </proc/$pid/cmdline 2>/dev/null || echo "unknown")
  case "$cmd" in
    *train_keepalive.py*) ;;
    *) echo "FOREIGN pid=$pid cmd=$cmd" ;;
  esac
done
'

waited=0
while true; do
  foreign_found=""
  for idx in 0 1 2 3 4 5 6 7; do
    out=$(run_on_worker "$idx" "$CHECK_FOREIGN_CMD")
    if [ -n "$out" ]; then
      foreign_found="${foreign_found} worker-${idx}: ${out};"
    fi
  done
  if [ -z "$foreign_found" ]; then
    break
  fi
  echo "WAIT_FOREIGN waited=${waited}s"
  if [ "$waited" -ge 240 ]; then
    echo "FOREIGN_WORKLOAD_TIMEOUT:${foreign_found}" >&2
    exit 4
  fi
  sleep 15
  waited=$((waited + 15))
done
echo "===ONLY_KEEPALIVE_OR_IDLE_ON_ALL_8_WORKERS=== waited=${waited}s"

# Snapshot exact train_keepalive.py command lines on worker-0 before pausing
for pid in $(npu-smi info 2>/dev/null | awk '/\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|/{print $4}' | sort -u); do
  cmd=$(tr '\0' ' ' </proc/$pid/cmdline 2>/dev/null | sed 's/ *$//' || true)
  case "$cmd" in *train_keepalive.py*) echo "$cmd" ;; esac
done | sort -u > "${KEEPALIVE_CMDS_FILE}" || true

restore_keepalive() {
  if [ "$KEEPALIVE_PAUSED" != "1" ]; then
    return
  fi
  echo "===RESTORE_KEEPALIVE==="
  if [ -s "${KEEPALIVE_CMDS_FILE}" ]; then
    while IFS= read -r kcmd; do
      [ -z "$kcmd" ] && continue
      for idx in 0 1 2 3 4 5 6 7; do
        run_on_worker "$idx" "set +u; source ${ENV_SH}; set -u; nohup ${kcmd} >/dev/null 2>&1 </dev/null &" || true
      done
    done < "${KEEPALIVE_CMDS_FILE}"
  fi
  KEEPALIVE_PAUSED=0
}
trap restore_keepalive EXIT

# Pause train_keepalive.py across all 8 workers by exact PID (never pkill -f self-match)
KILL_KA_CMD='
for pid in $(npu-smi info 2>/dev/null | awk "/\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|/{print \$4}" | sort -u); do
  cmd=$(tr "\0" " " </proc/$pid/cmdline 2>/dev/null || true)
  case "$cmd" in *train_keepalive.py*) kill -TERM "$pid" 2>/dev/null || true ;; esac
done
'
KEEPALIVE_PAUSED=1
for idx in 0 1 2 3 4 5 6 7; do
  run_on_worker "$idx" "$KILL_KA_CMD"
done
sleep 3

total_busy=0
for idx in 0 1 2 3 4 5 6 7; do
  b=$(run_on_worker "$idx" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true")
  total_busy=$((total_busy + b))
done
if [ "$total_busy" != "0" ]; then
  echo "NPUS_STILL_BUSY_AFTER_PAUSE total_busy=${total_busy}" >&2
  exit 5
fi
# Refresh NFS cache on peer workers
for idx in 1 2 3 4 5 6 7; do
  run_on_worker "$idx" "ls -la ${BIN_DIR}/full5_distributed_host ${BIN_DIR}/full5_distributed.o ${BIN_DIR}/full5_distributed_profiled.o >/dev/null"
done
echo "===ALL_64_NPUS_IDLE==="

# 3. Run clean 64P 5-Pool timing + 96-core profile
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
  for off in 0 1 2 3 4 5 6 7; do
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 20 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} --split32 1 ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    if [ "$off" = "0" ]; then
      bash -c "$cmd" &
    else
      $SSH_PEER "root@${JOB}-worker-${off}.${JOB}" "$cmd" &
    fi
    pids+=("$!")
  done
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "CLEAN_FAILED ${label}" >&2
    tail -n 25 "${ldir}/launcher_n0.log" >&2 || true
    local r0e=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
    if [ -n "$r0e" ]; then tail -n 25 "$r0e" >&2 || true; fi
    exit 6
  fi
  grep -E 'FULL5_VERIFY|FULL5_BENCH_SUMMARY' "${ldir}/launcher_n0.log" 2>/dev/null || true
  local r0=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
  if [ -n "$r0" ]; then
    grep -A 5 'Slowest rank=' "$r0" 2>/dev/null | head -n 6 || true
    grep -m 1 'G Bubble Causes' "$r0" 2>/dev/null || true
    grep -m 1 'Pool W (16 AIV):' "$r0" 2>/dev/null || true
  fi
}

# 4. Run 64P Rank 0 msprof L2Cache capture
run_ep64_l2pmu() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local extra_py="$4"
  local extra_host="$5"
  local pdir="${LOG_ROOT}/pmu_${label}_L2"
  local ldir="${LOG_ROOT}/pmulog_${label}_L2"
  mkdir -p "$pdir" "$ldir"
  local pids=()
  for off in 1 2 3 4 5 6 7; do
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --split32 1 ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    $SSH_PEER "root@${JOB}-worker-${off}.${JOB}" "$cmd" &
    pids+=("$!")
  done
  local common_args="--binary ${BIN_DIR}/full5_distributed.o --nnodes 8 --node-rank 0 --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --tokens 1024 --tmax 0 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 --block-slots 0 --route balanced --ng 32 --nw 16 --nd 32 --ns 16 --nc 0 --split32 1 --send-order out_fm_first --rank-cq 0 --intra-node auto --qp-ports auto --batch-metadata auto --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-mode each --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} ${extra_host} --timeout 240"
  local mpids=()
  for lr in 1 2 3 4 5 6 7; do
    "${BIN_DIR}/full5_distributed_host" ${common_args} --local-rank "${lr}" --device-id "${lr}" > "${ldir}/rank_${lr}.log" 2>&1 &
    mpids+=("$!")
  done
  msprof --output="${pdir}" --aic-metrics=L2Cache --l2=on --application="${BIN_DIR}/full5_distributed_host ${common_args} --local-rank 0 --device-id 0" > "${ldir}/msprof_r0.log" 2>&1 &
  mpids+=("$!")
  local fail=0
  for p in "${mpids[@]}" "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "PMU_WARN ${label} failed" >&2
  fi
}

# Exact gmm_opt constants:
#   k252      = 234607075  (252cc42 default: bit27 + rot8, 6-slot)
#   k7e29_R3  = 3187397091 (7e29404 default: bit27 + HalfA + AutoL2 + Ring3)
#   k7e29_R2  = 2113655267 (7e29404 Ring2 + rot8)
#   k_f6_16   = 1039896835 (16-AIV clean: k252 without 32|64|128|16384 + HalfA + AutoL2, 6-slot)
#   k_r2_16   = 2113638659 (16-AIV clean + Ring2)

run_ep64_clean "V2_252_F6_Rot8"    0 234607075  0 "--w-rotate 8"
run_ep64_clean "V2_Def_R3_Rot8"    1 3187397091 1 "--w-rotate 8"
run_ep64_clean "V2_R2_Rot8"        2 2113655267 1 "--w-rotate 8"
run_ep64_clean "V2_R2_Rot8_rd2K"   3 2113655267 1 "--w-rotate 8 --w-read-grain 2"
run_ep64_clean "V2_F6_16_sb1K"     4 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3"
run_ep64_clean "V2_F6_16_sb2K"     5 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"
run_ep64_clean "V2_R2_16_sb2K"     6 2113638659 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"
run_ep64_clean "V2_R2_16_sb1K"     7 2113638659 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3"

echo ""
echo "===PMU_L2_START==="
run_ep64_l2pmu "V2_Def_R3_Rot8" 10 3187397091 "--w-rotate 8" "--w-rotate 8 --w-rotate-gran 2"
run_ep64_l2pmu "V2_F6_16_sb1K"  11 1039896835 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3" "--w-rotate 0 --w-sbsr 1 --w-read-grain 3"
run_ep64_l2pmu "V2_F6_16_sb2K"  12 1039896835 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2" "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"
run_ep64_l2pmu "V2_R2_16_sb2K"  13 2113638659 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2" "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"

python3 - "$LOG_ROOT" <<'PYEOF'
import csv, glob, os, sys
root = sys.argv[1]
labels = ["V2_Def_R3_Rot8", "V2_F6_16_sb1K", "V2_F6_16_sb2K", "V2_R2_16_sb2K"]
print("=== PMU L2Cache Rank 0 (mean of last 3 measured iters) ===")
print("  {:<16s} | {:>6s} | {:>8s} | {:>8s} | {:>8s} | {:>8s} | {:>8s} | {:>8s} | {:>8s}".format(
    "Config", "Dur_us", "AIC_Hit%", "AIC_RHit", "AIC_RVic", "AIC_WVic", "AIV_Hit%", "AIV_RHit", "AIV_WVic"))
for lb in labels:
    fs = sorted(glob.glob(os.path.join(root, f"pmu_{lb}_L2", "**", "op_summary_*.csv"), recursive=True))
    if not fs:
        print(f"  {lb:<16s} | NO_CSV")
        continue
    with open(fs[-1], newline="") as f:
        rows = [r for r in csv.DictReader(f) if "megamoe_pooled_full5" in r.get("Op Name", "")]
    sl = rows[-3:] if len(rows) >= 3 else rows
    if not sl:
        print(f"  {lb:<16s} | NO_ROWS")
        continue
    def avg(*ks):
        vals = []
        for r in sl:
            for k in ks:
                if k in r and r[k] not in ("", "N/A", "NA", None):
                    try:
                        vals.append(float(r[k]))
                        break
                    except ValueError:
                        pass
        return sum(vals) / len(vals) if vals else 0.0
    dur = avg("Task Duration(us)")
    rh = avg("aic_read_local_l2_hit", "aic_l2_cache_read_hit", "l2_cache_read_hit")
    rm = avg("aic_read_local_l2_miss", "aic_l2_cache_read_miss")
    rv = avg("aic_read_local_l2_victim", "aic_l2_cache_read_victim", "l2_cache_read_victim")
    wv = avg("aic_write_local_l2_victim", "aic_l2_cache_write_victim", "l2_cache_write_victim")
    aic_hit = avg("aic_l2_cache_hit_rate", "l2_cache_hit_rate")
    if aic_hit == 0.0 and (rh + rm + rv) > 0:
        aic_hit = 100.0 * rh / (rh + rm + rv)
    vrh = avg("aiv_read_local_l2_hit", "aiv_l2_cache_read_hit")
    vrm = avg("aiv_read_local_l2_miss")
    vrv = avg("aiv_read_local_l2_victim")
    vwh = avg("aiv_write_local_l2_hit", "aiv_l2_cache_write_hit")
    vwm = avg("aiv_write_local_l2_miss")
    vwv = avg("aiv_write_local_l2_victim", "aiv_l2_cache_write_victim")
    aiv_hit = avg("aiv_l2_cache_hit_rate")
    if aiv_hit == 0.0 and (vrh + vrm + vrv + vwh + vwm + vwv) > 0:
        aiv_hit = 100.0 * (vrh + vwh) / (vrh + vrm + vrv + vwh + vwm + vwv)
    print(f"  {lb:<16s} | {dur:6.2f} | {aic_hit:7.2f}% | {rh/1e6:7.2f}M | {rv/1e6:7.2f}M | {wv/1e3:7.1f}K | {aiv_hit:7.2f}% | {vrh/1e3:7.1f}K | {vwv/1e3:7.1f}K")
PYEOF
echo "===ALL_DONE==="
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()
    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))

    job_text = args["job_text"]
    win_user = args.get("win_user", "hapi-dhp")
    parsed = mw.parse_job_text(job_text)
    key_file = resolve_key(parsed)
    entry = parsed["entry"]
    job_id = parsed["job_id"]
    job_name = f"ma-job-{job_id}"

    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    base_ssh = [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=20",
        "-o", "ServerAliveCountMax=30",
        "-o", "StrictHostKeyChecking=no",
        "-o", f"UserKnownHostsFile={'NUL' if sys.platform == 'win32' else '/dev/null'}",
        "-o", "LogLevel=ERROR",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
    ]

    skip_build = bool(args.get("skip_build", False))
    if not skip_build:
        tar_path = SCRIPT_DIR / "src_v2_sbsr.tar.gz"
        remote_src = f"/mnt/sfsturbo/tilexr/workspaces/{win_user}/repos/deepgemm-v2-sbsr-7e29"
        unpack_cmd = (
            f"mkdir -p {remote_src}.staging && rm -rf {remote_src}.staging/* "
            f"&& tar xzf - -C {remote_src}.staging "
            f"&& rm -rf {remote_src}.old "
            f"&& ([ ! -d {remote_src} ] || mv {remote_src} {remote_src}.old) "
            f"&& mv {remote_src}.staging {remote_src} && rm -rf {remote_src}.old"
        )
        up = subprocess.run(
            [*base_ssh, unpack_cmd],
            input=tar_path.read_bytes(),
            capture_output=True,
            timeout=180,
        )
        if up.returncode != 0:
            print(clean_text(f"Upload failed rc={up.returncode}: {up.stderr.decode('utf-8','replace')[-1200:]}"), file=sys.stderr)
            return 2

    script = (
        REMOTE_SCRIPT_TMPL
        .replace("__JOB_NAME__", job_name)
        .replace("__WIN_USER__", win_user)
        .replace("__SKIP_BUILD__", "1" if skip_build else "0")
        .replace("\r\n", "\n")
    )
    proc = subprocess.run(
        [*base_ssh, "bash -s"],
        input=script.encode("utf-8"),
        capture_output=True,
        timeout=840,
    )
    out = clean_text(proc.stdout.decode("utf-8", "replace"))
    err = clean_text(proc.stderr.decode("utf-8", "replace"))
    if proc.returncode != 0:
        print(f"Remote failed rc={proc.returncode}\n{err[-1500:]}\n---STDOUT_TAIL---\n{out[-1500:]}", file=sys.stderr)
        return proc.returncode

    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]
    print(out[:14000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
