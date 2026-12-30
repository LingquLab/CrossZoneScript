#!/usr/bin/env python3
"""Deploy merged full5-670us (wgs-v2-c1 Step C1+B1+B2 + wgs-v3 Scheme B + Pool W sbsr/rd1K + Combine18 D_end unblock) on 64P."""
from __future__ import annotations

import argparse
import base64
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
SRC_DIR="/mnt/sfsturbo/tilexr/workspaces/${WIN_USER}/repos/deepgemm-full5-670us"
BIN_DIR="${SRC_DIR}/bin_full5_ep64_670us"
LOG_ROOT="/tmp/tilexr/${WIN_USER}/${JOB}/ep64_670us"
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

run_on_worker() {
  local idx="$1"
  local cmd="$2"
  if [ "$idx" = "0" ]; then
    bash -c "$cmd"
  else
    $SSH_PEER "root@${JOB}-worker-${idx}.${JOB}" "$cmd"
  fi
}

MASTER_NODE=""
NODES=()
# If __NODES__ == "auto", pick whichever Dual-Pod 4+4 group (G0: 0..3+8..11 or G1: 4..7+12..15)
# stays free of foreign workloads across 2 consecutive checks (8s apart).
REQ_NODES="__NODES__"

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

CHECK_FOREIGN_CMD='
pids=$(npu-smi info 2>/dev/null | awk "/\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|/{print \$4}" | sort -u)
for pid in $pids; do
  cmd=$(tr "\0" " " </proc/$pid/cmdline 2>/dev/null || echo "unknown")
  case "$cmd" in
    *train_keepalive.py*) ;;
    *) echo "FOREIGN pid=$pid cmd=${cmd:0:90}" ;;
  esac
done
'

check_group_free() {
  local grp=("$@")
  for idx in "${grp[@]}"; do
    local out
    out=$(run_on_worker "$idx" "$CHECK_FOREIGN_CMD" 2>/dev/null | grep '^FOREIGN ' | head -n 1 || true)
    if [ -n "$out" ]; then
      echo "w${idx}:${out}"
      return 1
    fi
  done
  return 0
}

waited=0
while true; do
  if [ "$REQ_NODES" = "auto" ]; then
    CAND_GROUPS=("4 5 6 7 12 13 14 15" "0 1 2 3 8 9 10 11")
  else
    CAND_GROUPS=("$REQ_NODES")
  fi
  chosen=""
  diag=""
  for cg in "${CAND_GROUPS[@]}"; do
    read -r -a arr <<< "$cg"
    if msg=$(check_group_free "${arr[@]}"); then
      sleep 8
      if msg2=$(check_group_free "${arr[@]}"); then
        chosen="$cg"
        break
      else
        diag="${diag} [${cg} busy2: ${msg2}]"
      fi
    else
      diag="${diag} [${cg} busy: ${msg}]"
    fi
  done
  if [ -n "$chosen" ]; then
    read -r -a NODES <<< "$chosen"
    break
  fi
  echo "WAIT_FOREIGN waited=${waited}s${diag}"
  if [ "$waited" -ge 300 ]; then
    echo "FOREIGN_WORKLOAD_TIMEOUT:${diag}" >&2
    exit 4
  fi
  sleep 15
  waited=$((waited + 15))
done

MASTER_NODE="${NODES[0]}"
MASTER_IP=$(run_on_worker "${MASTER_NODE}" "hostname -I | awk '{print \$1}'" | tail -n 1 | tr -d '[:space:]')
echo "===ENV=== nodes=(${NODES[*]}) MASTER_NODE=${MASTER_NODE} MASTER_IP=${MASTER_IP} CANN=${ASCEND_HOME_PATH} TILEXR=${TILEXR_PREFIX}"
echo "===ONLY_KEEPALIVE_OR_IDLE_ON_NODES=== waited=${waited}s"

run_on_worker "${MASTER_NODE}" '
for pid in $(npu-smi info 2>/dev/null | awk "/\| [0-7][[:space:]]+\|[[:space:]]+[0-9]+[[:space:]]+\|/{print \$4}" | sort -u); do
  cmd=$(tr "\0" " " </proc/$pid/cmdline 2>/dev/null | sed "s/ *$//" || true)
  case "$cmd" in *train_keepalive.py*) echo "$cmd" ;; esac
done | sort -u
' > "${KEEPALIVE_CMDS_FILE}" || true

restore_keepalive() {
  if [ "$KEEPALIVE_PAUSED" != "1" ]; then
    return
  fi
  echo "===RESTORE_KEEPALIVE==="
  if [ -s "${KEEPALIVE_CMDS_FILE}" ]; then
    while IFS= read -r kcmd; do
      [ -z "$kcmd" ] && continue
      for idx in "${NODES[@]}"; do
        run_on_worker "$idx" "set +u; source ${ENV_SH}; set -u; nohup ${kcmd} >/dev/null 2>&1 </dev/null &" >/dev/null 2>&1 || true
      done
    done < "${KEEPALIVE_CMDS_FILE}"
  fi
  KEEPALIVE_PAUSED=0
}
trap restore_keepalive EXIT

KILL_KA_CMD='python3 -c "
import os, signal, subprocess, time
def ka_pids():
    out = subprocess.check_output([\"npu-smi\", \"info\"], text=True, stderr=subprocess.DEVNULL)
    pids = set()
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(\"|\")]
        if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit():
            pids.add(int(parts[2]))
    res = []
    for pid in pids:
        try:
            cmd = open(f\"/proc/{pid}/cmdline\", \"rb\").read().decode(\"utf-8\", \"ignore\")
            if \"train_keepalive.py\" in cmd:
                res.append(pid)
        except Exception:
            pass
    return res
for sig in (signal.SIGTERM, signal.SIGKILL):
    ps = ka_pids()
    if not ps:
        break
    for pid in ps:
        try: os.kill(pid, sig)
        except Exception: pass
    time.sleep(3)
"'
KEEPALIVE_PAUSED=1
for idx in "${NODES[@]}"; do
  run_on_worker "$idx" "$KILL_KA_CMD" >/dev/null 2>&1 &
done
wait

total_busy=64
for attempt in 1 2 3 4 5; do
  sleep 2
  total_busy=0
  busy_detail=""
  for idx in "${NODES[@]}"; do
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
for idx in "${NODES[@]}"; do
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
  echo ""
  echo ">>> ${label} (gmm_opt=${gopt} ver=${ver} extra='${extra_py}')"
  local pids=()
  for off in 0 1 2 3 4 5 6 7; do
    local widx="${NODES[$off]}"
    local cmd="set -euo pipefail; set +u; source ${ENV_SH}; set -u; export PYTHONPYCACHEPREFIX=${PYTHONPYCACHEPREFIX}; export ASCEND_CACHE_PATH=${ASCEND_CACHE_PATH}; mkdir -p ${ldir}; python3 ${SRC_DIR}/tests/megamoe_pooled/run_full5_distributed.py --nnodes 8 --node-rank ${off} --local-ranks 8 --master-addr ${MASTER_IP} --master-port 29700 --domain ${dom} --build-dir ${BIN_DIR} --log-dir ${ldir} --tokens 1024 --local-experts 6 --topk 6 --shared 1 --verify ${ver} --warmup 4 --iterations 19 --clock-align 1 --cold-l2 1 --profile 1 --gmm-opt ${gopt} --split32 1 --combine-intra mesh ${extra_py} --timeout 240 > ${ldir}/launcher_n${off}.log 2>&1"
    run_on_worker "${widx}" "$cmd" >/dev/null 2>&1 &
    pids+=("$!")
  done
  local fail=0
  for idx_p in "${!pids[@]}"; do
    rc=0
    wait "${pids[$idx_p]}" || rc=$?
    if [ "$rc" != "0" ]; then
      fail=1
      local fw="${NODES[$idx_p]}"
      echo "CLEAN_FAILED ${label} off=${idx_p} worker=${fw} rc=${rc}" >&2
      run_on_worker "${fw}" "tail -n 15 ${ldir}/launcher_n${idx_p}.log 2>/dev/null || true" >&2 || true
    fi
  done
  if [ "$fail" != "0" ]; then
    exit 6
  fi
  run_on_worker "${MASTER_NODE}" "
    grep -E 'FULL5_VERIFY|FULL5_BENCH_SUMMARY' ${ldir}/launcher_n0.log 2>/dev/null || true
    r0=\$(ls ${ldir}/full5-node0-*/rank_0.log 2>/dev/null | head -n 1 || true)
    if [ -n \"\$r0\" ]; then
      grep -A 5 'Slowest rank=' \"\$r0\" 2>/dev/null | head -n 6 || true
      grep -m 1 'G Bubble Causes' \"\$r0\" 2>/dev/null || true
      grep -m 1 'Pool W (16 AIV):' \"\$r0\" 2>/dev/null || true
    fi
    tr0=\$(ls ${ldir}/full5-node0-*/profile/chrome_trace_rank0_rank0.json 2>/dev/null | head -n 1 || true)
    if [ -n \"\$tr0\" ]; then
      python3 -c 'import base64,sys; exec(base64.b64decode(sys.argv[1]).decode())' '__TRACE_B64__' \"\$tr0\"
    fi
  "
}

# 7-point orthogonal ablation on Dual-Pod 4+4 (merged full5-670us):
#   3187398627 = 3187397091 | 512 | 1024 (wgs-v2-c1 Ring3+rot8, Scheme B OFF)
#   3187397091 = wgs-v2-c1 Ring3+rot8 + wgs-v3 Scheme B ON
#   1039896835 = 6-slot 16-AIV clean + HalfA + AutoL2 + wgs-v3 Scheme B ON

run_ep64_clean "C1_R3_Rot8_NoV3"    20 3187398627 1 "--w-rotate 8 --w-sbsr 0 --w-read-grain 0 --early-w-reduce 0 --send-early-reduce 0"
run_ep64_clean "C1_R3_Rot8_V3"      21 3187397091 1 "--w-rotate 8 --w-sbsr 0 --w-read-grain 0 --early-w-reduce 0 --send-early-reduce 0"
run_ep64_clean "C1_R3_Rot8_rd1K_V3" 22 3187397091 0 "--w-rotate 8 --w-sbsr 0 --w-read-grain 3 --early-w-reduce 0 --send-early-reduce 0"
run_ep64_clean "C1_F6_sb1K_V3"      23 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3 --early-w-reduce 0 --send-early-reduce 0"
run_ep64_clean "C1_F6_e1sb1K_V3"    24 1039896835 0 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3 --w-throttle-e1 1 --early-w-reduce 0 --send-early-reduce 0"
run_ep64_clean "C1_F6_sb1K_V3_B1B2" 25 1039896835 1 "--w-rotate 0 --w-sbsr 1 --w-read-grain 3 --early-w-reduce 1 --send-early-reduce 1"
run_ep64_clean "C1_R3_Rot8_V3_B1B2" 26 3187397091 0 "--w-rotate 8 --w-sbsr 0 --w-read-grain 0 --early-w-reduce 1 --send-early-reduce 1"

echo "===ALL_DONE==="
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()
    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))

    job_text = args["job_text"]
    win_user = args.get("win_user", "hapi-dhp")
    nodes = args.get("nodes", "8 9 10 11 12 13 14 15")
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
        tar_path = SCRIPT_DIR / "src_670us.tar.gz"
        remote_src = f"/mnt/sfsturbo/tilexr/workspaces/{win_user}/repos/deepgemm-full5-670us"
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

    trace_py = """
import json, sys
d = json.load(open(sys.argv[2]))
evs = d.get("traceEvents", d)
by = {}
for e in evs:
    if e.get("ph") != "X":
        continue
    nm = e.get("name", "")
    if nm in ("SharedGMM1", "SharedGMM2", "G_Idle_Tail", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce"):
        ts = e.get("ts", 0.0); dur = e.get("dur", 0.0); te = ts + dur
        mn, mx, sd = by.get(nm, (1e9, 0.0, 0.0))
        by[nm] = (min(mn, ts), max(mx, te), sd + dur)
parts = []
for k in ("SharedGMM1", "SharedGMM2", "G_Idle_Tail", "W1_ReadyPub", "W2_ReadyPub", "C_SendData", "C_Reduce"):
    if k in by:
        mn, mx, sd = by[k]
        parts.append(f"{k}={mn:.1f}->{mx:.1f}(sum={sd:.0f})" if k == "G_Idle_Tail" else f"{k}={mn:.1f}->{mx:.1f}")
print("  Trace(r0): " + " | ".join(parts))
""".strip()
    trace_b64 = base64.b64encode(trace_py.encode("utf-8")).decode("ascii")

    script = (
        REMOTE_SCRIPT_TMPL
        .replace("__JOB_NAME__", job_name)
        .replace("__WIN_USER__", win_user)
        .replace("__NODES__", str(nodes))
        .replace("__SKIP_BUILD__", "1" if skip_build else "0")
        .replace("__TRACE_B64__", trace_b64)
        .replace("\r\n", "\n")
    )
    proc = subprocess.run(
        [*base_ssh, "bash -s"],
        input=script.encode("utf-8"),
        capture_output=True,
        timeout=950,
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
