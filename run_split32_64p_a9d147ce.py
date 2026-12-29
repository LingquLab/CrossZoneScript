import os
import re
import subprocess
import sys


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def ssh_cmd(key: str, remote_cmd: str) -> list[str]:
    return [
        "ssh", "-i", key,
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=6",
        "-o", "LogLevel=ERROR",
        "-p", "31634",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        remote_cmd,
    ]


def main() -> int:
    key = os.path.join(os.path.expanduser("~"), ".ssh", "public_huabei3_fp8.pem")
    if not os.path.isfile(key):
        print(f"Missing SSH key: {key}", file=sys.stderr)
        return 2

    remote_sh = r"""
set -euo pipefail
JOB="ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
REPO="/mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab"
TILEXR_INSTALL="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"

echo "=== CHECK_BINARIES ==="
ls -lh "$REPO/build/split32_base.o" "$REPO/build/split32_interleave.o" "$REPO/build/dispatch_multirank_host"

# Front 64P first 32P (w0..w3 -> ranks 0..31) + Back 64P first 32P (w8..w11 -> ranks 32..63)
WORKERS=(0 1 2 3 8 9 10 11)
echo "WORKERS=${WORKERS[*]}"

pkill -9 -f dispatch_multirank_host 2>/dev/null || true
for idx in 1 2 3 8 9 10 11; do
  h="${JOB}-worker-${idx}.${JOB}"
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" \
    "pkill -9 -f dispatch_multirank_host 2>/dev/null || true" 2>/dev/null || true
done
sleep 1

MASTER_HOST="${JOB}-worker-0.${JOB}"
MASTER_IP=$(getent hosts "$MASTER_HOST" | awk '{print $1}' | head -n 1)
echo "MASTER_IP=${MASTER_IP}"

run_ep64_split32() {
  local VARIANT="$1"
  local PHASE="$2"
  local PORT="$3"
  local TXR_PORT="$4"
  local DOMAIN="$5"
  local OBJ="$REPO/build/split32_${VARIANT}.o"
  local OUT_BASE="/mnt/sfsturbo/tilexr/workspaces/admin/runs/dispatch_opt_ab/a9_ep64_s32_${VARIANT}_${PHASE}"
  rm -rf "$OUT_BASE"
  mkdir -p "$OUT_BASE"

  local LAUNCHER="$OUT_BASE/launch_node.sh"
  cat > "$LAUNCHER" <<EOS
#!/usr/bin/env bash
set -euo pipefail
NODE_RANK="\$1"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH="${TILEXR_INSTALL}/lib64:\${LD_LIBRARY_PATH:-}"
export TILEXR_COMM_ID="${MASTER_IP}:${TXR_PORT}"
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_a9s32_${VARIANT}_${PHASE}_n\${NODE_RANK}"
mkdir -p "\$ASCEND_PROCESS_LOG_PATH"
PIDS=()
for LR in 0 1 2 3 4 5 6 7; do
  RANK=\$((NODE_RANK * 8 + LR))
  RDIR="${OUT_BASE}/rank\${RANK}"
  mkdir -p "\$RDIR"
  EXTRA=()
  if [ "${PHASE}" = "trace" ]; then
    EXTRA+=(--trace-dir "\$RDIR")
  fi
  timeout 180 "${REPO}/build/dispatch_multirank_host" "${OBJ}" \
    "${MASTER_IP}" "${PORT}" 64 "\$RANK" "\$LR" \
    32 1024 --split32 1 --clock-align 0 \
    --phase "${PHASE}" --warmup 10 --iters 20 \
    --t-list 1024 \
    --backend urma --intra-node urma \
    --tilexr-prefix "${TILEXR_INSTALL}" --tilexr-domain "${DOMAIN}" \
    "\${EXTRA[@]}" > "\$RDIR/stdout.log" 2>&1 &
  PIDS+=(\$!)
done
FAIL=0
for p in "\${PIDS[@]}"; do
  wait "\$p" || FAIL=1
done
exit \$FAIL
EOS
  chmod +x "$LAUNCHER"

  for idx in 1 2 3 8 9 10 11; do
    h="${JOB}-worker-${idx}.${JOB}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" "ls -la $REPO/build $OUT_BASE >/dev/null" 2>/dev/null || true
  done

  local PIDS=()
  for nr in 1 2 3 4 5 6 7; do
    local idx="${WORKERS[$nr]}"
    local h="${JOB}-worker-${idx}.${JOB}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222 "root@${h}" \
      "bash $LAUNCHER $nr > $OUT_BASE/node_${nr}_w${idx}.log 2>&1" &
    PIDS+=($!)
  done

  local RC0=0
  bash "$LAUNCHER" 0 > "$OUT_BASE/node_0_w0.log" 2>&1 || RC0=$?
  local FAIL=""
  if [ "$RC0" -ne 0 ]; then FAIL="n0(rc=$RC0)"; fi
  for i in "${!PIDS[@]}"; do
    local nr=$((i + 1))
    local rc=0
    wait "${PIDS[$i]}" || rc=$?
    if [ "$rc" -ne 0 ]; then FAIL="${FAIL} n${nr}(rc=$rc)"; fi
  done

  echo "=== RUN a9_ep64_s32 ${VARIANT} ${PHASE} FAIL=${FAIL:-NONE} ==="
  grep -E 'VERIFY|PASS|FAIL|T=1024|BENCH|bench|ACL|wall|p50|p95|mean|trace|clock|summary|DISPATCH|TILEXR-PORTS|SendDoorbell|RecvPlan|RecvHelp|DEnd|FusedRoute|Stage4|PoolBarrier|RecvArrival' "$OUT_BASE/rank0/stdout.log" | tail -n 45 || true
  if [ -n "$FAIL" ]; then
    echo "--- rank0 tail ---"
    tail -n 25 "$OUT_BASE/rank0/stdout.log" || true
    echo "--- first error across ranks ---"
    grep -rnE 'ACL error|FAIL|ERROR|Fault RAS|Missing' "$OUT_BASE"/rank*/stdout.log 2>/dev/null | head -n 15 || true
    return 1
  fi
  if [ "${PHASE}" = "trace" ]; then
    python3 - "$OUT_BASE/rank0" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
jsons = sorted(d.glob("*.json"))
for p in jsons:
    if "summary" in p.name.lower(): continue
    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    evs = data.get("traceEvents", data) if isinstance(data, dict) else data
    if not isinstance(evs, list): continue
    by = {}
    for e in evs:
        if isinstance(e, dict) and e.get("ph") in ("X", "i"):
            by.setdefault(str(e.get("name", "")), []).append(e)
    for nm in ("FusedRouteMetaCount", "SendDoorbell", "SendReadyIssue", "RecvPlanEmit", "RecvHelpCopy", "RecvXReadyPub", "PoolBarrierWait"):
        if nm in by:
            es = by[nm]
            ts = sorted(float(x["ts"]) for x in es if "ts" in x)
            du = sorted(float(x["dur"]) for x in es if "dur" in x)
            if du:
                print(f"  EV {nm:20s} cnt={len(es):4d} ts=[{ts[0]:.2f}..{ts[-1]:.2f}] dur_p50={du[len(du)//2]:.2f} dur_max={du[-1]:.2f}")
            else:
                print(f"  EV {nm:20s} cnt={len(es):4d} ts=[{ts[0]:.2f}..{ts[-1]:.2f}]")
    if "RecvPlanEmit" in by:
        rp = sorted(by["RecvPlanEmit"], key=lambda x: float(x["ts"]))
        for x in rp[:4]:
            print(f"    FIRST_PLAN ts={float(x['ts']):.2f} dur={float(x.get('dur',0)):.2f} end={float(x['ts'])+float(x.get('dur',0)):.2f} args={x.get('args')}")
PY
  fi
  return 0
}

run_ep64_split32 base trace 29940 30140 50
run_ep64_split32 base msprof 29950 30150 51
run_ep64_split32 interleave trace 29960 30160 52
run_ep64_split32 interleave msprof 29970 30170 53
echo "=== ALL_A9_EP64_SPLIT32_AB_DONE ==="
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=480)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== CHECK_BINARIES ==="):
            start = i
            break
    trimmed = "\n".join(lines[start:])
    if p.returncode != 0:
        print((trimmed[-2200:] + "\n" + err[-600:])[-2800:], file=sys.stderr)
        return p.returncode
    print(trimmed[:62000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
