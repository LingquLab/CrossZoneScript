#!/usr/bin/env python3
"""Fast 64P step-by-step ablation isolating Opt-1 (DynRing2), Opt-2 (GU=DROP/Z=NAC), BalancedPoolMap, and Opt-3 (HalfDom)."""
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
BIN_DIR="${SRC_DIR}/bin_full5_ep64_opt123"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_ablate_hd"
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

check_group_busy() {
  local base="$1"
  local tb=0
  for off in 0 1 2 3 4 5 6 7; do
    local idx=$((base + off))
    local b=0
    if [ "$idx" = "0" ]; then
      b=$(npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true)
    else
      b=$($SSH_PEER "root@${JOB}-worker-${idx}.${JOB}" "npu-smi info 2>/dev/null | grep -cE '\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|' || true" </dev/null)
    fi
    tb=$((tb + b))
  done
  echo "$tb"
}

GROUP_BASE=""
waited=0
while true; do
  b8=$(check_group_busy 8)
  if [ "$b8" = "0" ]; then GROUP_BASE=8; break; fi
  b0=$(check_group_busy 0)
  if [ "$b0" = "0" ]; then GROUP_BASE=0; break; fi
  echo "WAIT_IDLE waited=${waited}s grp0=${b0} grp8=${b8}"
  if [ "$waited" -ge 180 ]; then echo "NPU_BUSY_TIMEOUT" >&2; exit 4; fi
  sleep 15
  waited=$((waited + 15))
done

if [ "$GROUP_BASE" = "0" ]; then
  MASTER_IP=$(hostname -I | awk '{print $1}')
else
  MASTER_IP=$($SSH_PEER "root@${JOB}-worker-8.${JOB}" "hostname -I | awk '{print \$1}'" </dev/null)
fi
echo "===ENV=== group_base=${GROUP_BASE} MASTER_IP=${MASTER_IP} waited=${waited}s"

run_case() {
  local label="$1"
  local dom="$2"
  local gopt="$3"
  local extra_py="$4"
  local ldir="${LOG_ROOT}/${label}"
  mkdir -p "$ldir"
  local pids=()
  for off in 0 1 2 3 4 5 6 7; do
    local idx=$((GROUP_BASE + off))
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify 0 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    if [ "$idx" = "0" ]; then
      bash -c "$cmd" &
    else
      $SSH_PEER "root@${JOB}-worker-${idx}.${JOB}" "$cmd" </dev/null &
    fi
    pids+=("$!")
  done
  local fail=0
  for p in "${pids[@]}"; do if ! wait "$p"; then fail=1; fi; done
  if [ "$fail" != "0" ]; then echo "CASE_FAILED ${label}" >&2; exit 6; fi

  echo ">>> ${label} (gmm_opt=${gopt} ${extra_py})"
  local pcmd="grep 'FULL5_BENCH_SUMMARY' ${ldir}/launcher_n0.log | tail -n 1 || true; r0=\$(ls ${ldir}/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true); if [ -n \"\$r0\" ]; then grep -A 4 'Cluster Means across all 64 ranks:' \"\$r0\" | head -n 5 || true; fi"
  if [ "$GROUP_BASE" = "0" ]; then bash -c "$pcmd"; else $SSH_PEER "root@${JOB}-worker-8.${JOB}" "$pcmd" </dev/null; fi
}

S32="--split32 1 --combine-intra mesh"
F5="--split32 0"

run_case "S32_Base_737"     30 737     "$S32"
run_case "S32_Opt1_DR2"     31 8705    "$S32"
run_case "S32_Opt12_Drop"   32 41473   "$S32"
run_case "S32_Opt12_DropZ"  33 43521   "$S32"
run_case "S32_Opt12_BalMap" 34 109057  "$S32"
run_case "S32_Opt123_Full"  35 2075137 "$S32"
run_case "F5_Opt12_DropZ"   36 43521   "$F5"
run_case "F5_Opt123_NoBal"  37 2009601 "$F5"
run_case "F5_Opt123_Full"   38 2075137 "$F5"

echo "AFTER_BUSY_NPUS=$(check_group_busy "$GROUP_BASE")"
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
        sys.stderr.write(clean_text(f"Remote failed rc={run_proc.returncode}\n{err[-1500:]}\n{out[-1000:]}")[:2800] + "\n")
        return run_proc.returncode
    sys.stdout.write(out[:60000])
    if not out.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
