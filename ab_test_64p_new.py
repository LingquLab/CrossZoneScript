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
            if "__pycache__" in p.parts or p.suffix == ".pyc" or "results" in p.parts:
                continue
            rel = p.relative_to(src_dir)
            if p.is_file():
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
        "-o", "LogLevel=ERROR",
        "-p", "31414",
        "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
        remote_cmd,
    ]


def main() -> int:
    key = os.path.join(os.path.expanduser("~"), ".ssh", "public_huabei3_fp8.pem")
    if not os.path.isfile(key):
        print(f"Missing SSH key: {key}", file=sys.stderr)
        return 2

    src_dir = Path(__file__).resolve().parent / "nic_hbm_bench"
    tar_bytes = make_tar_gz(src_dir)
    print(f"PACKED_TAR_BYTES: {len(tar_bytes)}")

    upload_cmd = (
        "mkdir -p /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging/* && "
        "tar -xzf - -C /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev && "
        "if [ -d /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench ]; then "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev; fi && "
        "mv /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.staging /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench && "
        "rm -rf /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench.prev && "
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
JOB="ma-job-61031558-95e1-47f2-8ee0-8fcb34a0036e"
REPO="/mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench"
TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
DEEP_GEMM_INC="/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dispatch-opt/deep_gemm/include"

echo "=== STEP1_BUILD ==="
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_PREFIX="$TILEXR_PREFIX"
export DEEP_GEMM_INCLUDE_DIR="$DEEP_GEMM_INC"
LOCAL_BUILD="/tmp/tilexr/admin/nic_hbm_bench_build_ab"
rm -rf "$LOCAL_BUILD"
mkdir -p "$LOCAL_BUILD" "$REPO/build"
bash "$REPO/build.sh" "$LOCAL_BUILD"
cp -f "$LOCAL_BUILD/nic_hbm_bench.o" "$REPO/build/nic_hbm_bench.o.tmp"
cp -f "$LOCAL_BUILD/nic_hbm_bench_host" "$REPO/build/nic_hbm_bench_host.tmp"
mv -f "$REPO/build/nic_hbm_bench.o.tmp" "$REPO/build/nic_hbm_bench.o"
mv -f "$REPO/build/nic_hbm_bench_host.tmp" "$REPO/build/nic_hbm_bench_host"
ls -lh "$REPO/build/nic_hbm_bench.o" "$REPO/build/nic_hbm_bench_host"

MASTER_HOST="${JOB}-worker-0.${JOB}"
MASTER_IP=$(getent hosts "$MASTER_HOST" | awk '{print $1}' | head -n 1)
echo "MASTER_IP=${MASTER_IP}"

run_mode() {
  local MODE="$1"
  local PORT="$2"
  local OUT_BASE="/mnt/sfsturbo/tilexr/workspaces/admin/runs/nic_hbm_bench/a5_64p_ab_${MODE}"
  rm -rf "$OUT_BASE"
  mkdir -p "$OUT_BASE"

  local LAUNCHER="$OUT_BASE/launch_node.sh"
  cat > "$LAUNCHER" <<EOS
#!/usr/bin/env bash
set -euo pipefail
NODE_RANK="\$1"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_PREFIX="${TILEXR_PREFIX}"
export LD_LIBRARY_PATH="\${TILEXR_PREFIX}/lib64:\${LD_LIBRARY_PATH:-}"
export PYTHONPYCACHEPREFIX="/tmp/tilexr/admin/nic_hbm_pycache"
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_ab_${MODE}_n\${NODE_RANK}"
mkdir -p "\$PYTHONPYCACHEPREFIX" "\$ASCEND_PROCESS_LOG_PATH"
cd ${REPO}
python3 run_nic_hbm_bench.py \
  --nnodes 8 --node-rank "\$NODE_RANK" --local-ranks 8 --device-ids 0,1,2,3,4,5,6,7 \
  --master-addr "${MASTER_IP}" --master-port "${PORT}" \
  --transport clos --suite quick --wqe-store "${MODE}" \
  --nic-qps 8 --total-mb 32 --trials 7 --cold-l2 1 \
  --timeout 180 --out-dir "${OUT_BASE}" --tag "a5_64p_ab_${MODE}" --skip-build
EOS
  chmod +x "$LAUNCHER"

  for idx in 1 2 3 4 5 6 7; do
    h="${JOB}-worker-${idx}.${JOB}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" "ls -la $REPO/build $OUT_BASE >/dev/null" 2>/dev/null || true
  done

  local PIDS=()
  for nr in 1 2 3 4 5 6 7; do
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

  echo "=== MODE_${MODE}_RESULT FAIL=${FAIL:-NONE} ==="
  grep -E '^\[VERIFY|^\[NIC-HBM-BENCH' "$OUT_BASE/node_0.log" || true
  if [ -n "$FAIL" ]; then
    tail -n 30 "$OUT_BASE/node_0.log" || true
    return 1
  fi
  echo "=== CSV_${MODE}_BEGIN ==="
  cat "$OUT_BASE/nic_hbm_results.csv"
  echo "=== CSV_${MODE}_END ==="
  return 0
}

set +e
run_mode wt 29820
RC_WT=$?
run_mode notalloc 29830
RC_NA=$?
echo "SUMMARY_RC wt=${RC_WT} notalloc=${RC_NA}"
exit 0
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=480)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("=== STEP1_BUILD ==="):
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
