#!/usr/bin/env python3
"""11-case apples-to-apples 64P ablation on Group B (worker-0,2,4,7,8,10,13,14) with safe keepalive pause/restore."""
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
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-opt123-8235b7f"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_opt123_v3"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_ablate_grpB"
KEEPALIVE_SCRIPT="/tmp/tilexr/l00826879/train_keepalive.py"
NODES=(0 2 4 7 8 10 13 14)
SSH_PEER="ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10 -o ServerAliveInterval=20 -o ServerAliveCountMax=15 -p 2222"

rm -rf "$LOG_ROOT"
mkdir -p "$LOG_ROOT"

ENV_SH=""
for cand in \
  /usr/local/Ascend/cann-9.2.2/set_env.sh \
  /usr/local/Ascend/ascend-toolkit/set_env.sh \
  /usr/local/Ascend/cann/set_env.sh; do
  if [ -f "$cand" ]; then ENV_SH="$cand"; break; fi
done
set +u
source "$ENV_SH"
set -u
export PYTHONPYCACHEPREFIX="/tmp/tilexr/${WIN_USER}/${JOB}/pycache"
export ASCEND_CACHE_PATH="/tmp/tilexr/${WIN_USER}/${JOB}/jit_cache"
mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_CACHE_PATH"

test -x "${BIN_DIR}/full5_distributed_host"
test -f "${BIN_DIR}/full5_distributed.o"
test -f "${BIN_DIR}/full5_distributed_profiled.o"

MASTER_IP=$(hostname -I | awk '{print $1}')
echo "===ENV=== nodes=(${NODES[*]}) MASTER_IP=${MASTER_IP} BIN=${BIN_DIR}"

# 1. Verify ZERO non-keepalive workloads on Group B nodes (never touch any real job)
for idx in "${NODES[@]}"; do
  if [ "$idx" = "0" ]; then
    other=$(npu-smi info 2>/dev/null | grep -E '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' | grep -cvE '\| python3[[:space:]]+\| 352' || true)
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    other=$($SSH_PEER "root@${fqdn}" "ls -la ${BIN_DIR}/full5_distributed_host ${BIN_DIR}/full5_distributed.o ${BIN_DIR}/full5_distributed_profiled.o >/dev/null; npu-smi info 2>/dev/null | grep -E '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' | grep -cvE '\| python3[[:space:]]+\| 352' || true" </dev/null)
  fi
  if [ "$other" != "0" ]; then
    echo "OTHER_WORKLOAD_ACTIVE worker=${idx} other=${other}" >&2
    exit 4
  fi
done
echo "===NO_OTHER_WORKLOAD_ON_GRPB==="

STOPPED_NODES=()
restore_keepalive() {
  if [ "${#STOPPED_NODES[@]}" -gt 0 ]; then
    echo ""
    echo "===RESTORING_KEEPALIVE=== nodes=(${STOPPED_NODES[*]})"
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

# 2. Pause ONLY train_keepalive.py across Group B nodes
for idx in "${NODES[@]}"; do
  STOPPED_NODES+=("$idx")
  if [ "$idx" = "0" ]; then
    pkill -f "^python3 ${KEEPALIVE_SCRIPT} " || true
  else
    fqdn="${JOB}-worker-${idx}.${JOB}"
    $SSH_PEER "root@${fqdn}" "pkill -f '^python3 ${KEEPALIVE_SCRIPT} ' || true" </dev/null
  fi
done
sleep 2

for idx in "${NODES[@]}"; do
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
echo "===ALL_64_NPUS_IDLE_ON_GRPB==="

run_case() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local extra_py="$4"
  local ldir="${LOG_ROOT}/${label}"
  mkdir -p "$ldir"
  local pids=()
  for off in 0 1 2 3 4 5 6 7; do
    local idx="${NODES[$off]}"
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 5 --iterations 20 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    if [ "$idx" = "0" ]; then
      bash -c "$cmd" &
    else
      $SSH_PEER "root@${JOB}-worker-${idx}.${JOB}" "$cmd" </dev/null &
    fi
    pids+=("$!")
  done
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then
    echo "CASE_FAILED ${label}" >&2
    tail -n 25 "${ldir}/launcher_n0.log" >&2 || true
    exit 6
  fi

  echo ">>> ${label} (gmm_opt=${gopt} ${extra_py})"
  grep 'FULL5_BENCH_SUMMARY' "${ldir}/launcher_n0.log" | tail -n 1 || true
  local r0=$(ls "${ldir}"/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
  if [ -n "$r0" ]; then
    grep -A 4 'Cluster Means across all 64 ranks:' "$r0" | head -n 5 || true
  fi
  local tr0=$(ls "${ldir}"/full5-node0-*/profile/chrome_trace_rank0_rank0.json 2>/dev/null | head -n 1 || true)
  if [ -n "$tr0" ]; then
    python3 - "$tr0" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
evs = d.get("traceEvents", d) if isinstance(d, dict) else d
by = {}
for e in evs:
    if e.get("ph") != "X": continue
    nm = e.get("name", ""); ts = e.get("ts", 0.0); te = ts + e.get("dur", 0.0)
    if nm in ("SharedGMM2", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce"):
        mn, mx = by.get(nm, (1e9, 0.0))
        by[nm] = (min(mn, ts), max(mx, te))
print("  Trace(r0): " + " | ".join(k + "=%.1f->%.1f" % by[k] for k in ("SharedGMM2", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce") if k in by))
PY
  fi
}

S32="--split32 1 --combine-intra mesh"
F5="--split32 0"

run_case "S32_Base_737"     40 737     "$S32"
run_case "S32_Base_TailSh"  41 2097889 "$S32"
run_case "S32_Opt1_DR2"     42 8705    "$S32"
run_case "S32_Opt12_Drop"   43 41473   "$S32"
run_case "S32_Opt12_DropZ"  44 43521   "$S32"
run_case "S32_Opt12_BalMap" 45 109057  "$S32"
run_case "S32_Opt123_Full"  46 2075137 "$S32"

run_case "F5_Base_737"      47 737     "$F5"
run_case "F5_Base_TailSh"   48 2097889 "$F5"
run_case "F5_Opt12_DropZ"   49 43521   "$F5"
run_case "F5_Opt123_NoBal"  50 2009601 "$F5"

echo "===ALL_11_CASES_DONE==="
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()
    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))

    parsed = mw.parse_job_text(args.get("job_text", ""))
    entry = parsed.get("entry")
    if not entry:
        sys.stderr.write("Missing ssh:// entry\n")
        return 2
    job_id = parsed.get("job_id") or args.get("job_id", "")
    job_name = job_id if job_id.startswith("ma-job-") else f"ma-job-{job_id}"
    win_user = args.get("user") or "hapi-dhp"

    key_file = resolve_key(parsed)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    base_ssh = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=15",
        "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={null_dev}",
        "-o", "LogLevel=ERROR", "-i", str(key_file), "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
    ]

    script = (
        REMOTE_SCRIPT_TMPL
        .replace("__JOB_NAME__", job_name)
        .replace("__WIN_USER__", win_user)
        .replace("\r\n", "\n")
    )
    run_proc = subprocess.run([*base_ssh, "bash -s"], input=script.encode("utf-8"), capture_output=True, timeout=600)
    out = clean_text(run_proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(run_proc.stderr.decode("utf-8", errors="replace"))
    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]
    if run_proc.returncode != 0:
        sys.stderr.write(clean_text(f"Remote failed rc={run_proc.returncode}\n{err[-1500:]}\n{out[-1200:]}")[:2800] + "\n")
        return run_proc.returncode
    sys.stdout.write(out[:60000])
    if not out.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
