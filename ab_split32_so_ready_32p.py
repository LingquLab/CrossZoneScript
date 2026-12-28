import io
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def make_tar_gz(src_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(src_dir)
                data = p.read_bytes().replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(name=str(rel).replace("\\", "/"))
                info.size = len(data)
                info.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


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
        "-p", "32228",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        remote_cmd,
    ]


def main() -> int:
    key = os.path.join(os.path.expanduser("~"), ".ssh", "public_huabei3_fp8.pem")
    if not os.path.isfile(key):
        print(f"Missing SSH key: {key}", file=sys.stderr)
        return 2

    src_dir = Path(__file__).resolve().parent / "dispatch_opt_ab"
    tar_bytes = make_tar_gz(src_dir)
    print(f"PACKED_TAR_BYTES: {len(tar_bytes)}")

    upload_cmd = (
        "mkdir -p /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.staging/* && "
        "tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.prev && "
        "if [ -d /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab ]; then "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.prev; fi && "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.staging /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab.prev && "
        "echo UPLOAD_OK"
    )
    p_up = subprocess.run(ssh_cmd(key, upload_cmd), input=tar_bytes, capture_output=True, timeout=60)
    if p_up.returncode != 0:
        err = clean(p_up.stderr.decode("utf-8", errors="replace"))
        out = clean(p_up.stdout.decode("utf-8", errors="replace"))
        print((out[-1500:] + "\n" + err[-1500:])[-2800:], file=sys.stderr)
        return p_up.returncode
    print("UPLOAD_OK")

    remote_sh = r"""
set -euo pipefail
JOB="ma-job-44c9ad1a-a667-4a18-8a25-532fdde1d670"
REPO="/mnt/sfsturbo/tilexr/workspaces/admin/repos/dispatch_opt_ab"
FALLBACK_INC="/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt/deep_gemm/include"
TILEXR_INSTALL="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
LOCAL_BUILD="/tmp/tilexr/admin/dispatch_opt_ab_build"

echo "=== STEP1_BUILD_SPLIT32 ==="
source /usr/local/Ascend/ascend-toolkit/set_env.sh
rm -rf "$LOCAL_BUILD"
mkdir -p "$LOCAL_BUILD" "$REPO/build"
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts

build_kernel() {
  local NAME="$1"
  local EXTRA_DEF="$2"
  echo "--- Building kernel $NAME ($EXTRA_DEF) ---"
  "$ASCEND_HOME_PATH/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only -std=c++20 \
    -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false \
    -Wno-deprecated-declarations \
    $EXTRA_DEF \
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

build_kernel "split32_base" ""
build_kernel "split32_interleave" "-DMEGAMOE_SPLIT32_INTERLEAVE_SO_READY"

echo "--- Building dispatch_multirank_host ---"
lib="$ASCEND_HOME_PATH/lib64"
comm=(-lhcomm -lc_sec)
if [[ -f "$lib/libhccl.so" ]]; then comm=(-lhccl "${comm[@]}"); fi
g++ -std=c++20 -O2 -pthread \
  -I"$REPO/deep_gemm/include" -I"$FALLBACK_INC" -I"$ASCEND_HOME_PATH/include" \
  "$REPO/tests/megamoe_pooled/dispatch_multirank_host.cpp" \
  -L"$lib" -Wl,-rpath,"$lib" -Wl,-rpath-link,"$lib" -Wl,--allow-shlib-undefined \
  -lascendcl "${comm[@]}" -ldl \
  -o "$LOCAL_BUILD/dispatch_multirank_host"
cp -f "$LOCAL_BUILD/dispatch_multirank_host" "$REPO/build/dispatch_multirank_host.tmp"
mv -f "$REPO/build/dispatch_multirank_host.tmp" "$REPO/build/dispatch_multirank_host"
ls -lh "$REPO/build/"

MASTER_HOST="${JOB}-worker-0.${JOB}"
MASTER_IP=$(getent hosts "$MASTER_HOST" | awk '{print $1}' | head -n 1)
echo "MASTER_IP=${MASTER_IP}"

run_ep32() {
  local VARIANT="$1"
  local PHASE="$2"
  local PORT="$3"
  local TXR_PORT="$4"
  local DOMAIN="$5"
  local OBJ="$REPO/build/split32_${VARIANT}.o"
  local OUT_BASE="/mnt/sfsturbo/tilexr/workspaces/admin/runs/dispatch_opt_ab/ep32_${VARIANT}_${PHASE}"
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
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_s32_${VARIANT}_${PHASE}_n\${NODE_RANK}"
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
    "${MASTER_IP}" "${PORT}" 32 "\$RANK" "\$LR" \
    32 1024 --split32 1 --clock-align 1 --clock-align-lead-us 50000 \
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

  for idx in 1 2 3; do
    h="${JOB}-worker-${idx}.${JOB}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" "ls -la $REPO/build $OUT_BASE >/dev/null" 2>/dev/null || true
  done

  local PIDS=()
  for nr in 1 2 3; do
    h="${JOB}-worker-${nr}.${JOB}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222 "root@${h}" \
      "bash $LAUNCHER $nr > $OUT_BASE/node_${nr}.log 2>&1" &
    PIDS+=($!)
  done

  local RC0=0
  bash "$LAUNCHER" 0 > "$OUT_BASE/node_0.log" 2>&1 || RC0=$?
  local FAIL=""
  if [ "$RC0" -ne 0 ]; then FAIL="n0(rc=$RC0)"; fi
  for i in "${!PIDS[@]}"; do
    local nr=$((i + 1))
    local rc=0
    wait "${PIDS[$i]}" || rc=$?
    if [ "$rc" -ne 0 ]; then FAIL="${FAIL} n${nr}(rc=$rc)"; fi
  done

  echo "=== RUN split32_ep32 ${VARIANT} ${PHASE} FAIL=${FAIL:-NONE} ==="
  grep -E 'VERIFY|PASS|FAIL|T=1024|BENCH|bench|ACL|wall|p50|p95|mean|trace|clock|summary|DISPATCH|TILEXR-PORTS|SendDoorbell|RecvPlan|RecvHelp|DEnd|FusedRoute' "$OUT_BASE/rank0/stdout.log" | tail -n 40 || true
  if [ -n "$FAIL" ]; then
    echo "--- rank0 tail ---"
    tail -n 25 "$OUT_BASE/rank0/stdout.log" || true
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

run_ep32 base trace 29940 30140 30
run_ep32 base msprof 29950 30150 31
run_ep32 interleave trace 29960 30160 32
run_ep32 interleave msprof 29970 30170 33
echo "=== ALL_SPLIT32_AB_DONE ==="
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=540)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== STEP1_BUILD_SPLIT32 ==="):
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
