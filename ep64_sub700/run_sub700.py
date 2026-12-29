#!/usr/bin/env python3
"""Deploy merged full5-sub700 (Combine Stage 18-L16 mesh + bit27 SPSC + Pool W sbsr/rd + Ring2/3 Fix1+2) on 64P."""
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
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-full5-sub700"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_sub700"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_sub700"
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
if [ -z "$TILEXR_PREFIX" ] || [ ! -f "${TILEXR_PREFIX}/lib64/libtile-comm.so" ]; then
  echo "TILEXR_SDK_NOT_FOUND" >&2
  exit 3
fi
export TILEXR_PREFIX

MASTER_IP=$(hostname -I | awk '{print $1}')
echo "===ENV=== host=$(hostname) MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH} TILEXR=${TILEXR_PREFIX}"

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
    out=$(run_on_worker "$idx" "$CHECK_FOREIGN_CMD" 2>/dev/null | grep '^FOREIGN ' || true)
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
        run_on_worker "$idx" "set +u; source ${ENV_SH}; set -u; nohup ${kcmd} >/dev/null 2>&1 </dev/null &" >/dev/null 2>&1 || true
      done
    done < "${KEEPALIVE_CMDS_FILE}"
  fi
  KEEPALIVE_PAUSED=0
}
trap restore_keepalive EXIT

KILL_KA_CMD='python3 -c "
import os, signal, subprocess
out = subprocess.check_output([\"npu-smi\", \"info\"], text=True, stderr=subprocess.DEVNULL)
pids = set()
for line in out.splitlines():
    parts = [p.strip() for p in line.split(\"|\")]
    if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit():
        pids.add(int(parts[2]))
for pid in pids:
    try:
        cmd = open(f\"/proc/{pid}/cmdline\", \"rb\").read().decode(\"utf-8\", \"ignore\")
        if \"train_keepalive.py\" in cmd:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass
"'
KEEPALIVE_PAUSED=1
for idx in 0 1 2 3 4 5 6 7; do
  run_on_worker "$idx" "$KILL_KA_CMD" >/dev/null 2>&1 &
done
wait

total_busy=64
for attempt in 1 2 3 4 5; do
  sleep 2
  total_busy=0
  busy_detail=""
  for idx in 0 1 2 3 4 5 6 7; do
    b=$(run_on_worker "$idx" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" 2>/dev/null | tail -n 1)
    b=${b:-0}
    total_busy=$((total_busy + b))
    if [ "$b" != "0" ]; then busy_detail="${busy_detail} w${idx}=${b}"; fi
  done
  if [ "$total_busy" = "0" ]; then break; fi
done
if [ "$total_busy" != "0" ]; then
  echo "NPUS_STILL_BUSY_AFTER_PAUSE total_busy=${total_busy}${busy_detail}" >&2
  exit 5
fi
for idx in 1 2 3 4 5 6 7; do
  run_on_worker "$idx" "ls -la ${BIN_DIR}/full5_distributed_host ${BIN_DIR}/full5_distributed.o ${BIN_DIR}/full5_distributed_profiled.o >/dev/null" >/dev/null 2>&1
done
echo "===ALL_64_NPUS_IDLE==="

run_ep64_clean() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local ver="$4"
  local extra_py="$5"
  local ldir="${LOG_ROOT}/clean_${label}"
  mkdir -p "$ldir"
  echo ""
  echo ">>> ${label} (gmm_opt=${gopt} ver=${ver} extra='${extra_py}')"
  local pids=()
  for off in 0 1 2 3 4 5 6 7; do
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 5 --iterations 20 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} --split32 1 --combine-intra mesh ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    if [ "$off" = "0" ]; then
      bash -c "$cmd" >/dev/null 2>&1 &
    else
      $SSH_PEER "root@${JOB}-worker-${off}.${JOB}" "$cmd" >/dev/null 2>&1 &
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
  local tr0=$(ls "${ldir}"/full5-node0-*/profile/chrome_trace_rank0_rank0.json 2>/dev/null | head -n 1 || true)
  if [ -n "$tr0" ]; then
    python3 - "$tr0" <<'PYT'
import json, sys
d = json.load(open(sys.argv[1]))
evs = d.get("traceEvents", d)
by = {}
for e in evs:
    if e.get("ph") != "X": continue
    nm = e.get("name", "")
    if nm in ("SharedGMM2", "G_Idle_Tail", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce"):
        ts = e.get("ts", 0.0); dur = e.get("dur", 0.0); te = ts + dur
        mn, mx, sd = by.get(nm, (1e9, 0.0, 0.0))
        by[nm] = (min(mn, ts), max(mx, te), sd + dur)
parts = []
for k in ("SharedGMM2", "G_Idle_Tail", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce"):
    if k in by:
        mn, mx, sd = by[k]
        parts.append(f"{k}={mn:.1f}->{mx:.1f}(sum={sd:.0f})" if k == "G_Idle_Tail" else f"{k}={mn:.1f}->{mx:.1f}")
print("  Trace(r0): " + " | ".join(parts))
PYT
  fi
}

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
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} --split32 1 --combine-intra mesh ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    $SSH_PEER "root@${JOB}-worker-${off}.${JOB}" "$cmd" >/dev/null 2>&1 &
    pids+=("$!")
  done
  local common_args="--binary ${BIN_DIR}/full5_distributed.o --nnodes 8 --node-rank 0 --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --tokens 1024 --tmax 0 --local-experts 6 --topk 6 --shared 1 --hidden 5120 --intermediate 2304 --block-slots 0 --route balanced --ng 32 --nw 16 --nd 32 --ns 16 --nc 0 --split32 1 --send-order out_fm_first --rank-cq 0 --combine-intra mesh --intra-node auto --qp-ports auto --batch-metadata auto --verify 0 --warmup 2 --iterations 5 --clock-align 1 --clock-align-mode each --clock-align-lead-us 500000 --cold-l2 1 --profile 0 --gmm-opt ${gopt} ${extra_host} --timeout 240"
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

# Merged tree: Combine Stage 18-L16 (--combine-intra mesh) + bit27 SPSC + Pool W sbsr/rd + Ring2/3 Fix1+2
#   k252      = 234607075  (6-slot + bit27 + rot8)
#   k7e29_R3  = 3187397091 (3-slot + bit27 + HalfA + AutoL2 + rot8)
#   k7e29_R2  = 2113655267 (2-slot + bit27 + HalfA + AutoL2 + rot8)
#   k_f6_16   = 1039896835 (6-slot + 16-AIV clean + HalfA + AutoL2)
#   k_r2_16   = 2113638659 (2-slot + 16-AIV clean + HalfA + AutoL2)
#   k_r2_16_kz= 2113638663 (k_r2_16 | 4 = AutoL2KeepZ Z=FV)

run_ep64_clean "S700_F6_Rot8"       0 234607075  1 "--w-rotate 8"
run_ep64_clean "S700_F6_Rot8_HA"    1 1039913443 1 "--w-rotate 8 --w-read-grain 2"
run_ep64_clean "S700_F6_16_sbsr"    2 1039896835 1 "--w-rotate 0 --w-sbsr 1"
run_ep64_clean "S700_F6_16_sb2K"    3 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"
run_ep64_clean "S700_F6_16_sb1K"    4 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3"
run_ep64_clean "S700_R3_Rot8_Fix"   5 3187397091 1 "--w-rotate 8"
run_ep64_clean "S700_R2_16_sbsr"    6 2113638659 1 "--w-rotate 0 --w-sbsr 1"
run_ep64_clean "S700_R2_16_sb2K"    7 2113638659 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"

echo ""
echo "===PMU_L2_START==="
run_ep64_l2pmu "S700_F6_16_sb1K" 10 1039896835 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3" "--w-rotate 0 --w-sbsr 1 --w-read-grain 3"
run_ep64_l2pmu "S700_F6_16_sb2K" 11 1039896835 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2" "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"
run_ep64_l2pmu "S700_R2_16_sb2K" 12 2113638659 "--w-rotate 0 --w-sbsr 1 --w-read-grain 2" "--w-rotate 0 --w-sbsr 1 --w-read-grain 2"

python3 - "$LOG_ROOT" <<'PYEOF'
import csv, glob, os, sys
root = sys.argv[1]
labels = ["S700_F6_16_sb1K", "S700_F6_16_sb2K", "S700_R2_16_sb2K"]
print("=== PMU L2Cache Rank 0 (mean of last 3 measured iters) ===")
for lb in labels:
    fs = sorted(glob.glob(os.path.join(root, f"pmu_{lb}_L2", "**", "op_summary_*.csv"), recursive=True))
    if not fs:
        print(f"  {lb:<16s} | NO_CSV"); continue
    rows = [r for r in csv.DictReader(open(fs[-1])) if "megamoe_pooled_full5" in r.get("Op Name", "")]
    sl = rows[-3:] if len(rows) >= 3 else rows
    if not sl:
        print(f"  {lb:<16s} | NO_ROWS"); continue
    def avg(*ks):
        vs = []
        for r in sl:
            for k in ks:
                if k in r and r[k] not in ("", "N/A", "NA", None):
                    try: vs.append(float(r[k])); break
                    except ValueError: pass
        return sum(vs) / len(vs) if vs else 0.0
    dur = avg("Task Duration(us)")
    rh = avg("aic_read_local_l2_hit", "aic_l2_cache_read_hit", "l2_cache_read_hit")
    rm = avg("aic_read_local_l2_miss", "aic_l2_cache_read_miss")
    rv = avg("aic_read_local_l2_victim", "aic_l2_cache_read_victim", "l2_cache_read_victim")
    wv = avg("aic_write_local_l2_victim", "aic_l2_cache_write_victim", "l2_cache_write_victim")
    ah = avg("aic_l2_cache_hit_rate", "l2_cache_hit_rate")
    if ah == 0.0 and rh + rm + rv > 0: ah = 100.0 * rh / (rh + rm + rv)
    vrh = avg("aiv_read_local_l2_hit", "aiv_l2_cache_read_hit")
    vrm = avg("aiv_read_local_l2_miss"); vrv = avg("aiv_read_local_l2_victim")
    vwh = avg("aiv_write_local_l2_hit", "aiv_l2_cache_write_hit")
    vwm = avg("aiv_write_local_l2_miss"); vwv = avg("aiv_write_local_l2_victim", "aiv_l2_cache_write_victim")
    vh = avg("aiv_l2_cache_hit_rate")
    if vh == 0.0 and vrh + vrm + vrv + vwh + vwm + vwv > 0:
        vh = 100.0 * (vrh + vwh) / (vrh + vrm + vrv + vwh + vwm + vwv)
    print(f"  {lb:<16s} | dur={dur:6.2f} | AIC_Hit={ah:6.2f}% RHit={rh/1e6:5.2f}M RVic={rv/1e6:5.2f}M WVic={wv/1e3:5.1f}K | AIV_Hit={vh:6.2f}% RHit={vrh/1e3:5.1f}K WVic={vwv/1e3:5.1f}K")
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
        tar_path = SCRIPT_DIR / "src_sub700.tar.gz"
        remote_src = f"/mnt/sfsturbo/tilexr/workspaces/{win_user}/repos/deepgemm-full5-sub700"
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
        timeout=900,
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
