#!/usr/bin/env python3
"""Compare T3 on t9_opt4 vs clock_34ce94e_noprof and check if T3 fails on t9_opt4 too."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31215}
KEY_PAIR = "public_huabei3_fp8"
W12_IP = "12.16.36.35"

SH = r"""
set -u
BUSY=$(for d in 0 1 2 3 4 5 6 7; do npu-smi info -t proc-mem -i $d | grep -c "Process id" || true; done | awk '{s+=$1} END {print s+0}')
if [ "$BUSY" != "0" ]; then echo "SKIP_BUSY=$BUSY"; exit 0; fi

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
ROUTES=/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8

run_test() {
  local label="$1"
  local inst="$2"
  local port="$3"
  local extra="$4"
  export LD_LIBRARY_PATH="$inst/lib64:${LD_LIBRARY_PATH:-}"
  export TILEXR_COMM_ID="127.0.0.1:$port"
  export TILEXR_ENABLE_UDMA=1
  local outd="/tmp/tilexr/admin/t3_cmp_$label"
  rm -rf "$outd" && mkdir -p "$outd"
  local t0=$(date +%s)
  local pids=()
  for r in 0 1 2 3 4 5 6 7; do
    timeout 35 "$inst/bin/tilexr_combine_ht_test" --mode local-pipeline --world 64 --rank $r --device $r --domain 209 \
      --tokens 8192 --hidden 7168 --topk 6 --experts 256 --iterations 3 --verify first-last \
      --routes "$ROUTES" --local-comm 1 --intra-cores 2 --reducers 8 --chunk 256 --splits 1 --wait 0 $extra \
      > "$outd/r${r}.out" 2>&1 &
    pids+=($!)
  done
  local rcs=()
  for p in "${pids[@]}"; do wait "$p"; rcs+=($?); done
  local t1=$(date +%s)
  echo "===TEST:$label elapsed=$((t1-t0))s rcs=${rcs[*]}==="
  grep -E "round=|status|error|pass" "$outd/r0.out" | tail -n 10 || true
}

run_test "t9_opt4" "/mnt/sfsturbo/tilexr/workspaces/admin/installs/t9_opt4" 29761 ""
run_test "34ce94e_chunk4096" "/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof" 29771 ""
"""


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    w12_cmd = f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {W12_IP} bash -s"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        w12_cmd,
    ]
    r = subprocess.run(cmd, input=SH.encode("utf-8"), capture_output=True, timeout=120)
    print(json.dumps({
        "ok": r.returncode == 0,
        "out": r.stdout.decode("utf-8", "replace")[-6000:],
        "err": r.stderr.decode("utf-8", "replace")[-1000:],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
