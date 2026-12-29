#!/usr/bin/env python3
"""Deploy DeepGEMM-Ascend opt123 to a ModelArts 8-node (64P) a5-e cluster and run end-to-end A/B + msprof PMU."""
from __future__ import annotations

import argparse
import json
import os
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
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub("", s)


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
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-opt123-8235b7f"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_opt123"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_opt123_v2"
SSH_PEER="ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=20 -o ServerAliveCountMax=15 -p 2222"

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

# 1. Build once on worker-0 only (CPU-only, zero NPU usage), unless already built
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

# 2. Pick an idle 8-node supernode group (0..7 or 8..15); wait politely up to 240s if busy
check_group_busy() {
  local base="$1"
  local tb=0
  for off in 0 1 2 3 4 5 6 7; do
    local idx=$((base + off))
    local b=0
    if [ "$idx" = "0" ]; then
      b=$(npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true)
    else
      local fqdn="${JOB}-worker-${idx}.${JOB}"
      b=$($SSH_PEER "root@${fqdn}" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" </dev/null)
    fi
    tb=$((tb + b))
  done
  echo "$tb"
}

GROUP_BASE=""
waited=0
while true; do
  b0=$(check_group_busy 0)
  if [ "$b0" = "0" ]; then
    GROUP_BASE=0
    break
  fi
  b8=$(check_group_busy 8)
  if [ "$b8" = "0" ]; then
    GROUP_BASE=8
    break
  fi
  echo "WAIT_IDLE waited=${waited}s grp0_busy=${b0} grp8_busy=${b8}"
  if [ "$waited" -ge 240 ]; then
    echo "NPU_BUSY_TIMEOUT waited=${waited}s grp0=${b0} grp8=${b8}" >&2
    exit 4
  fi
  sleep 15
  waited=$((waited + 15))
done

if [ "$GROUP_BASE" = "0" ]; then
  MASTER_IP=$(hostname -I | awk '{print $1}')
else
  MASTER_IP=$($SSH_PEER "root@${JOB}-worker-8.${JOB}" "hostname -I | awk '{print \$1}'" </dev/null)
fi
for off in 0 1 2 3 4 5 6 7; do
  idx=$((GROUP_BASE + off))
  if [ "$idx" != "0" ]; then
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "ls -la ${BIN_DIR}/full5_distributed_host ${BIN_DIR}/full5_distributed.o ${BIN_DIR}/full5_distributed_profiled.o >/dev/null" </dev/null
  fi
done
echo "===ALL_64_NPUS_IDLE=== group_base=${GROUP_BASE} MASTER_IP=${MASTER_IP} waited=${waited}s"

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
  echo ">>> CLEAN ${label} (gmm_opt=${gopt} verify=${ver} extra='${extra_py}' base=${GROUP_BASE})"
  local pids=()
  for off in 0 1 2 3 4 5 6 7; do
    local idx=$((GROUP_BASE + off))
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    if [ "$idx" = "0" ]; then
      bash -c "$cmd" &
    else
      fqdn="${JOB}-worker-${idx}.${JOB}"
      $SSH_PEER "root@${fqdn}" "$cmd" </dev/null &
    fi
    pids+=("$!")
  done
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "CLEAN_FAILED ${label}" >&2
    if [ "$GROUP_BASE" = "0" ]; then
      tail -n 30 "${ldir}/launcher_n0.log" >&2 || true
      local r0e=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
      if [ -n "$r0e" ]; then tail -n 30 "$r0e" >&2 || true; fi
    else
      $SSH_PEER "root@${JOB}-worker-8.${JOB}" "tail -n 30 ${ldir}/launcher_n0.log || true" </dev/null >&2 || true
    fi
    exit 6
  fi
  local parse_cmd="grep -E 'FULL5_VERIFY|FULL5_BENCH_SUMMARY' ${ldir}/launcher_n0.log 2>/dev/null || true; r0=\$(ls ${ldir}/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true); if [ -n \"\$r0\" ]; then grep -A 5 'Slowest rank=' \"\$r0\" 2>/dev/null | head -n 6 || true; grep -m 1 'G Bubble Causes' \"\$r0\" 2>/dev/null || true; grep -m 1 'Pool W (16 AIV):' \"\$r0\" 2>/dev/null || true; fi; tr0=\$(ls ${ldir}/full5-node0-*/profile/chrome_trace_rank0_rank0.json 2>/dev/null | head -n 1 || true); if [ -n \"\$tr0\" ]; then python3 -c \"import json; d=json.load(open('\$tr0')); evs=d.get('traceEvents',d); by={}\nfor e in evs:\n if e.get('ph')!='X': continue\n nm=e.get('name',''); ts=e.get('ts',0.0); te=ts+e.get('dur',0.0)\n if nm in ('SharedGMM1','SharedGMM2','W1_ReadyPub','W2_ReadyPub','C_SendData','C_Reduce'): mn,mx=by.get(nm,(1e9,0.0)); by[nm]=(min(mn,ts),max(mx,te))\nprint('  Trace(r0): ' + ' | '.join(f'{k}={by[k][0]:.1f}->{by[k][1]:.1f}' for k in ('SharedGMM2','W1_ReadyPub','W2_ReadyPub','C_SendData','C_Reduce') if k in by))\" || true; fi"
  if [ "$GROUP_BASE" = "0" ]; then
    bash -c "$parse_cmd"
  else
    $SSH_PEER "root@${JOB}-worker-8.${JOB}" "$parse_cmd" </dev/null
  fi
}

# 4. 64P Rank 0 msprof PMU capture (runs rank 0..7 on node-rank 0 = worker-${GROUP_BASE})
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
  for off in 1 2 3 4 5 6 7; do
    local idx=$((GROUP_BASE + off))
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1" </dev/null &
    pids+=("$!")
  done

  local common_args="--binary ${BIN_DIR}/full5_distributed.o --nnodes 8 --node-rank 0 --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --tokens 1024 --tmax 0 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 --block-slots 0 --route balanced --ng 32 --nw 16 --ns 16 ${extra_host} --intra-node auto --qp-ports auto --batch-metadata auto --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-mode each --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --timeout 240"

  local n0_cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; mkdir -p ${pdir} ${ldir}; mpids=(); for lr in 1 2 3 4 5 6 7; do ${BIN_DIR}/full5_distributed_host ${common_args} --local-rank \${lr} --device-id \${lr} > ${ldir}/rank_\${lr}.log 2>&1 & mpids+=(\"\$!\"); done; msprof --output=${pdir} --aic-metrics=${metric} ${extra_flag} --application=\"${BIN_DIR}/full5_distributed_host ${common_args} --local-rank 0 --device-id 0\" > ${ldir}/msprof_r0.log 2>&1 & mpids+=(\"\$!\"); mf=0; for mp in \"\${mpids[@]}\"; do if ! wait \"\$mp\"; then mf=1; fi; done; exit \$mf"

  if [ "$GROUP_BASE" = "0" ]; then
    bash -c "$n0_cmd" &
  else
    $SSH_PEER "root@${JOB}-worker-8.${JOB}" "$n0_cmd" </dev/null &
  fi
  pids+=("$!")

  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "PMU_FAILED ${label}_${metric}" >&2
    exit 7
  fi
}

S32_PY="--split32 1 --combine-intra mesh"
S32_HOST="--nd 32 --nc 0 --split32 1 --send-order out_fm_first --rank-cq 0 --combine-intra mesh"
F5_PY="--split32 0"
F5_HOST="--nd 16 --nc 16"

# Mode A: Latest trunk fastest 64P mode (--split32 1 --combine-intra mesh)
run_ep64_clean "S32_Base_737"     0  737     0 "$S32_PY"
run_ep64_clean "S32_Opt23_Full6"  1  2067169 1 "$S32_PY"
run_ep64_clean "S32_Opt123_DR2_KZ" 2 2073089 1 "$S32_PY"
run_ep64_clean "S32_Opt123_DR2_AZ" 3 2075137 1 "$S32_PY"
run_ep64_clean "S32_Opt123_DR3_AZ" 4 2083329 1 "$S32_PY"

# Mode B: Classic 5-pool (16W+16D+16S+16C, --split32 0)
run_ep64_clean "F5_Base_737"      5  737     0 "$F5_PY"
run_ep64_clean "F5_Opt123_DR2_AZ" 6  2075137 1 "$F5_PY"

echo ""
echo "===COLLECTING_64P_MSPROF_PMU==="
run_ep64_pmu "S32_Base_737"      L2Cache 10 737     "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Base_737"      Memory  11 737     "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt23_Full6"   L2Cache 12 2067169 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt23_Full6"   Memory  13 2067169 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_DR2_AZ" L2Cache 14 2075137 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_DR2_AZ" Memory  15 2075137 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_DR3_AZ" L2Cache 16 2083329 "$S32_PY" "$S32_HOST"
run_ep64_pmu "S32_Opt123_DR3_AZ" Memory  17 2083329 "$S32_PY" "$S32_HOST"

echo ""
echo "===PARSE_64P_PMU==="
PMU_PARSE_PY='
import csv, glob, os, sys
root = sys.argv[1]
CONFIGS = ["S32_Base_737", "S32_Opt23_Full6", "S32_Opt123_DR2_AZ", "S32_Opt123_DR3_AZ"]
def pf(v):
    if v is None: return None
    s = str(v).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"): return None
    try: return float(s)
    except ValueError: return None
def load_full5_rows(sub):
    files = sorted(glob.glob(os.path.join(root, sub, "**", "op_summary_*.csv"), recursive=True))
    if not files: return []
    with open(files[0], newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        return [x for x in r if "full5" in (x.get("Op Name", "") or "").lower()]
def avg_col(rows, col):
    vs = [pf(x.get(col)) for x in rows]
    vs = [v for v in vs if v is not None]
    return sum(vs) / len(vs) if vs else 0.0
print("L2Cache PMU (Rank0 mean last 3 iters):")
print(f"  {\"Config\":<17s} | {\"Dur\":>6s} | {\"AIC_Hit%\":>8s} | {\"AIC_RHit\":>8s} | {\"AIC_RVic\":>8s} | {\"AIC_WVic\":>8s} | {\"AIV_Hit%\":>8s} | {\"AIV_RHit\":>8s} | {\"AIV_WHit\":>8s} | {\"AIV_WVic\":>8s}")
for cfg in CONFIGS:
    rows = load_full5_rows(f"pmu_{cfg}_L2Cache")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)")
    arh = avg_col(meas, "aic_read_local_l2_hit"); arm = avg_col(meas, "aic_read_local_l2_miss"); arv = avg_col(meas, "aic_read_local_l2_victim")
    awv = avg_col(meas, "aic_write_local_l2_victim")
    vrh = avg_col(meas, "aiv_read_local_l2_hit"); vrm = avg_col(meas, "aiv_read_local_l2_miss"); vrv = avg_col(meas, "aiv_read_local_l2_victim")
    vwh = avg_col(meas, "aiv_write_local_l2_hit"); vwv = avg_col(meas, "aiv_write_local_l2_victim")
    ahr = 100.0 * arh / (arh + arm + arv) if (arh + arm + arv) > 0 else 0.0
    vhr = 100.0 * vrh / (vrh + vrm + vrv) if (vrh + vrm + vrv) > 0 else 0.0
    print(f"  {cfg:<17s} | {dur:6.1f} | {ahr:7.2f}% | {arh/1e6:7.2f}M | {arv/1e6:7.2f}M | {awv/1e3:7.1f}K | {vhr:7.2f}% | {vrh/1e3:7.1f}K | {vwh/1e3:7.1f}K | {vwv/1e3:7.1f}K")
print("Memory PMU (Rank0 whole-chip GB/s = AIC*32, AIV*64):")
print(f"  {\"Config\":<17s} | {\"Dur\":>6s} | {\"AIC_R\":>7s} | {\"AIC_W\":>7s} | {\"AIV_R\":>7s} | {\"AIV_W\":>7s}")
for cfg in CONFIGS:
    rows = load_full5_rows(f"pmu_{cfg}_Memory")
    meas = rows[2:] if len(rows) > 2 else rows
    dur = avg_col(meas, "Task Duration(us)")
    ar = avg_col(meas, "aic_main_mem_read_bw(GB/s)") * 32.0; aw = avg_col(meas, "aic_main_mem_write_bw(GB/s)") * 32.0
    vr = avg_col(meas, "aiv_main_mem_read_bw(GB/s)") * 64.0; vw = avg_col(meas, "aiv_main_mem_write_bw(GB/s)") * 64.0
    print(f"  {cfg:<17s} | {dur:6.1f} | {ar:7.1f} | {aw:7.1f} | {vr:7.1f} | {vw:7.1f}")
'
if [ "$GROUP_BASE" = "0" ]; then
  python3 - "$LOG_ROOT" <<< "$PMU_PARSE_PY"
else
  $SSH_PEER "root@${JOB}-worker-8.${JOB}" "python3 - ${LOG_ROOT}" <<< "$PMU_PARSE_PY"
fi

echo ""
echo "===AFTER_64P_NPU==="
busy_after=$(check_group_busy "$GROUP_BASE")
echo "AFTER_BUSY_NPUS=${busy_after}"
echo "===DONE==="
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()
    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))

    parsed = mw.parse_job_text(args.get("job_text", ""))
    entry = parsed.get("entry")
    if not entry:
        sys.stderr.write("Missing ssh:// entry in job_text\n")
        return 2

    job_id = parsed.get("job_id") or args.get("job_id", "")
    if not job_id:
        sys.stderr.write("Missing job_id in job_text\n")
        return 2
    job_name = job_id if job_id.startswith("ma-job-") else f"ma-job-{job_id}"
    win_user = args.get("user") or os.environ.get("USERNAME") or os.environ.get("USER") or "user"

    key_file = resolve_key(parsed)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    base_ssh = [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=20",
        "-o", "ServerAliveCountMax=15",
        "-o", "StrictHostKeyChecking=no",
        "-o", f"UserKnownHostsFile={null_dev}",
        "-o", "LogLevel=ERROR",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
    ]

    skip_build = bool(args.get("skip_build", False))
    if not skip_build:
        tar_path = SCRIPT_DIR / "src_opt123.tar.gz"
        if not tar_path.is_file():
            sys.stderr.write(f"Missing src_opt123.tar.gz at {tar_path}\n")
            return 2

        src_dir = f"/mnt/sfsturbo/tilexr/workspaces/{win_user}/repos/deepgemm-opt123-8235b7f"
        upload_cmd = (
            f"set -euo pipefail; "
            f"mkdir -p /mnt/sfsturbo/tilexr/workspaces/{win_user}/repos; "
            f"stg={src_dir}.stage.$$; rm -rf \"$stg\"; mkdir -p \"$stg\"; "
            f"tar -xzf - -C \"$stg\"; "
            f"if [ -d {src_dir} ]; then mv {src_dir} {src_dir}.old.$$; fi; "
            f"mv \"$stg\" {src_dir}; "
            f"rm -rf {src_dir}.old.$$ || true; "
            f"echo __UPLOAD_OK__"
        )
        with open(tar_path, "rb") as f_in:
            up = subprocess.run([*base_ssh, upload_cmd], stdin=f_in, capture_output=True, timeout=180)
        if up.returncode != 0 or b"__UPLOAD_OK__" not in up.stdout:
            err = clean_text(up.stderr.decode("utf-8", errors="replace"))[-2000:]
            sys.stderr.write(f"Upload failed rc={up.returncode}: {err}\n")
            return 1

    script = (
        REMOTE_SCRIPT_TMPL
        .replace("__JOB_NAME__", job_name)
        .replace("__WIN_USER__", win_user)
        .replace("__SKIP_BUILD__", "1" if skip_build else "0")
        .replace("\r\n", "\n")
    )
    run_proc = subprocess.run(
        [*base_ssh, "bash -s"],
        input=script.encode("utf-8"),
        capture_output=True,
        timeout=int(args.get("timeout", 1100)),
    )
    out = clean_text(run_proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(run_proc.stderr.decode("utf-8", errors="replace"))
    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]

    if run_proc.returncode != 0:
        msg = f"Remote run failed rc={run_proc.returncode}\n---STDERR---\n{err[-1500:]}\n---STDOUT_TAIL---\n{out[-1200:]}"
        sys.stderr.write(clean_text(msg)[:2800] + "\n")
        return run_proc.returncode

    sys.stdout.write(out[:60000])
    if not out.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
