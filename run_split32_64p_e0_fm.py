import os
import re
import subprocess
import sys
from pathlib import Path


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

    hdr = Path(__file__).resolve().parent / "dispatch_opt_ab" / "deep_gemm" / "include" / "deep_gemm" / "megamoe_pooled" / "dispatch" / "dispatch.hpp"
    hdr_bytes = hdr.read_bytes().replace(b"\r\n", b"\n")
    up_cmd = (
        "cat > /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab/deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp.tmp && "
        "mv -f /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab/deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp.tmp "
        "/mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab/deep_gemm/include/deep_gemm/megamoe_pooled/dispatch/dispatch.hpp && "
        "echo HDR_OK"
    )
    p_up = subprocess.run(ssh_cmd(key, up_cmd), input=hdr_bytes, capture_output=True, timeout=60)
    if p_up.returncode != 0:
        print(clean(p_up.stderr.decode("utf-8", errors="replace"))[-2000:], file=sys.stderr)
        return p_up.returncode
    print("HDR_UPLOAD_OK")

    remote_sh = r"""
set -euo pipefail
JOB="ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
REPO="/mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab"
FALLBACK_INC="/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt/deep_gemm/include"
TILEXR_INSTALL="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
LOCAL_BUILD="/tmp/tilexr/admin/dispatch_opt_ab_e0fm"

echo "=== BUILD_E0_AND_FM_SO ==="
source /usr/local/Ascend/ascend-toolkit/set_env.sh
rm -rf "$LOCAL_BUILD"
mkdir -p "$LOCAL_BUILD"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts

build_k() {
  local NAME="$1"
  local DEF="$2"
  "$ASCEND_HOME_PATH/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only -std=c++20 \
    -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false \
    -Wno-deprecated-declarations \
    $DEF \
    -I"$REPO/deep_gemm/include" \
    -I"$FALLBACK_INC" \
    -I"$ASCEND_HOME_PATH/include" \
    -I"$ASCEND_HOME_PATH/$(uname -m)-linux/asc/include/adv_api" \
    -I"$TILEXR_INSTALL/include" \
    -c "$REPO/tests/megamoe_pooled/dispatch_snapshot.asc" \
    -o "$LOCAL_BUILD/${NAME}.rel.o"
  "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
    "$LOCAL_BUILD/${NAME}.rel.o" -o "$LOCAL_BUILD/${NAME}.o"
  cp -f "$LOCAL_BUILD/${NAME}.o" "$REPO/build/${NAME}.o.tmp"
  mv -f "$REPO/build/${NAME}.o.tmp" "$REPO/build/${NAME}.o"
}

build_k "split32_fm_so" "-DMEGAMOE_SPLIT32_FM_SO_ONLY"
build_k "split32_e0_so_fm_so" "-DMEGAMOE_SPLIT32_E0_SO_FM_SO"
ls -lh "$REPO/build/split32_base.o" "$REPO/build/split32_fm_so.o" "$REPO/build/split32_e0_so_fm_so.o"

WORKERS=(0 1 2 3 8 9 10 11)
MASTER_HOST="${JOB}-worker-0.${JOB}"
MASTER_IP=$(getent hosts "$MASTER_HOST" | awk '{print $1}' | head -n 1)
echo "MASTER_IP=${MASTER_IP}"

run_ep64() {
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
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_a9e0_${VARIANT}_${PHASE}_n\${NODE_RANK}"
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

  echo "=== RUN ${VARIANT} ${PHASE} FAIL=${FAIL:-NONE} ==="
  grep -E 'VERIFY|PASS|FAIL|T=1024|BENCH|bench|wall|p50|p95|mean|DISPATCH-TRACE|TTFB|SendDoorbell|RecvPlanEmit|RecvHelpCopy|RecvXReadyPub' "$OUT_BASE/rank0/stdout.log" | tail -n 35 || true
  if [ -n "$FAIL" ]; then
    tail -n 20 "$OUT_BASE/rank0/stdout.log" || true
    return 1
  fi
  if [ "${PHASE}" = "trace" ]; then
    python3 - "$OUT_BASE/rank0" <<'PY'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
for p in sorted(d.glob("*.json")):
    if "summary" in p.name.lower(): continue
    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    evs = data.get("traceEvents", data) if isinstance(data, dict) else data
    if not isinstance(evs, list): continue
    by = {}
    for e in evs:
        if isinstance(e, dict) and e.get("ph") in ("X", "i"):
            by.setdefault(str(e.get("name", "")), []).append(e)
    if "RecvPlanEmit" in by:
        rp = sorted(by["RecvPlanEmit"], key=lambda x: float(x["ts"]))
        print(f"  RecvPlanEmit(48): first={float(rp[0]['ts']):.2f}..{float(rp[0]['ts'])+float(rp[0].get('dur',0)):.2f} | b7={float(rp[7]['ts']):.2f} | last={float(rp[-1]['ts'])+float(rp[-1].get('dur',0)):.2f}")
    if "RecvXReadyPub" in by:
        rx = sorted(by["RecvXReadyPub"], key=lambda x: float(x["ts"]))
        print(f"  RecvXReadyPub(48): b0={float(rx[0]['ts']):.2f} | b7={float(rx[7]['ts']):.2f} | last={float(rx[-1]['ts']):.2f}")
PY
  fi
  return 0
}

run_ep64 fm_so trace 29940 30140 60
run_ep64 fm_so msprof 29950 30150 61
run_ep64 e0_so_fm_so trace 29960 30160 62
run_ep64 e0_so_fm_so msprof 29970 30170 63
echo "=== ALL_E0_FM_DONE ==="
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=540)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== BUILD_E0_AND_FM_SO ==="):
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
