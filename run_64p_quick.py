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
        "-o", "LogLevel=ERROR",
        "-p", "30350",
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
JOB="ma-job-f3a20d18-0add-4d70-a453-35ef24717764"
REPO="/mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench"
TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
OUT_BASE="/mnt/sfsturbo/tilexr/workspaces/admin/runs/nic_hbm_bench/a5_64p_clos_quick"
rm -rf "$OUT_BASE"
mkdir -p "$OUT_BASE"

# Interleave front 32P (w0..w3) and back 32P (w8..w11) so partner_rank = (node_rank ^ 1) pairs cross-supernode!
WORKERS=(0 8 1 9 2 10 3 11)
MASTER_HOST="${JOB}-worker-0.${JOB}"
MASTER_IP=$(getent hosts "$MASTER_HOST" | awk '{print $1}' | head -n 1)
echo "MASTER_IP=${MASTER_IP}"
echo "WORKERS=${WORKERS[*]}"

# Write per-node launcher script on SFS Turbo
LAUNCHER="$OUT_BASE/launch_node.sh"
cat > "$LAUNCHER" <<'EOS'
#!/usr/bin/env bash
set -euo pipefail
NODE_RANK="$1"
MASTER_IP="$2"
OUT_BASE="$3"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_PREFIX="/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix"
export LD_LIBRARY_PATH="${TILEXR_PREFIX}/lib64:${LD_LIBRARY_PATH:-}"
export PYTHONPYCACHEPREFIX="/tmp/tilexr/admin/nic_hbm_pycache"
export ASCEND_PROCESS_LOG_PATH="/tmp/tilexr/admin/plog_n${NODE_RANK}"
mkdir -p "$PYTHONPYCACHEPREFIX" "$ASCEND_PROCESS_LOG_PATH"
cd /mnt/sfsturbo/tilexr/workspaces/admin/repos/nic_hbm_bench
python3 run_nic_hbm_bench.py \
  --nnodes 8 --node-rank "$NODE_RANK" --local-ranks 8 --device-ids 0,1,2,3,4,5,6,7 \
  --master-addr "$MASTER_IP" --master-port 29800 \
  --transport clos --suite quick --nic-qps 8 --total-mb 32 --trials 7 --cold-l2 1 \
  --timeout 180 --out-dir "$OUT_BASE" --tag a5_64p_clos_quick --skip-build
EOS
chmod +x "$LAUNCHER"

# Refresh NFS lookup on peers
for idx in 8 1 9 2 10 3 11; do
  h="${JOB}-worker-${idx}.${JOB}"
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 2222 "root@${h}" "ls -la $OUT_BASE >/dev/null" 2>/dev/null || true
done

# Launch peers (node_rank 1..7) in background, node_rank 0 in foreground
PIDS=()
for nr in 1 2 3 4 5 6 7; do
  idx="${WORKERS[$nr]}"
  h="${JOB}-worker-${idx}.${JOB}"
  ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 2222 "root@${h}" \
    "bash $LAUNCHER $nr $MASTER_IP $OUT_BASE > $OUT_BASE/node_${nr}_w${idx}.log 2>&1" &
  PIDS+=($!)
done

RC0=0
bash "$LAUNCHER" 0 "$MASTER_IP" "$OUT_BASE" > "$OUT_BASE/node_0_w0.log" 2>&1 || RC0=$?

FAIL_NODES=""
if [ "$RC0" -ne 0 ]; then
  FAIL_NODES="n0(rc=$RC0)"
fi
for i in "${!PIDS[@]}"; do
  nr=$((i + 1))
  rc=0
  wait "${PIDS[$i]}" || rc=$?
  if [ "$rc" -ne 0 ]; then
    FAIL_NODES="${FAIL_NODES} n${nr}(rc=$rc)"
  fi
done

echo "RUN_FAIL_NODES=${FAIL_NODES:-NONE}"
if [ -n "$FAIL_NODES" ]; then
  echo "=== NODE 0 LOG TAIL ==="
  tail -n 60 "$OUT_BASE/node_0_w0.log" || true
  for nr in 1 2 3 4 5 6 7; do
    idx="${WORKERS[$nr]}"
    if [ -f "$OUT_BASE/node_${nr}_w${idx}.log" ]; then
      echo "=== NODE ${nr} (w${idx}) LOG TAIL ==="
      tail -n 20 "$OUT_BASE/node_${nr}_w${idx}.log" || true
    fi
  done
  exit 1
fi

echo "=== MD_REPORT ==="
cat "$OUT_BASE/nic_hbm_results.md"
echo "=== CSV_PATH ==="
echo "$OUT_BASE/nic_hbm_results.csv"
""".lstrip()

    p = subprocess.run(ssh_cmd(key, "bash -s"), input=remote_sh.encode("utf-8"), capture_output=True, timeout=360)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    # Strip ModelArts banner
    lines = out.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("MASTER_IP="):
            start = i
            break
    trimmed = "\n".join(lines[start:])
    if p.returncode != 0:
        print((trimmed[-2200:] + "\n" + err[-600:])[-2800:], file=sys.stderr)
        return p.returncode
    print(trimmed[:60000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
