#!/usr/bin/env python3
"""Run 5 iterations of T3 with DIAG_LS and DIAG_READY_R0 on worker-12 to catch exact failing chunk/reducer."""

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
BLD=/tmp/tilexr/admin/build_34ce94e_noprof
BIN="$BLD/src/moonep/combine_ht/tilexr_combine_ht_test"
export LD_LIBRARY_PATH="$BLD/src/ep/combine_ht:$BLD/src/diagnostics:$BLD/src/comm:/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/lib64:${LD_LIBRARY_PATH:-}"
export TILEXR_COMM_ID=127.0.0.1:29741
export TILEXR_ENABLE_UDMA=1
ROUTES=/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8

rm -rf /tmp/tilexr/admin/t3_diag5 && mkdir -p /tmp/tilexr/admin/t3_diag5
pids=()
for r in 0 1 2 3 4 5 6 7; do
  timeout 45 "$BIN" --mode local-pipeline --world 64 --rank $r --device $r --domain 209 \
    --tokens 8192 --hidden 7168 --topk 6 --experts 256 --iterations 5 --verify first-last \
    --routes "$ROUTES" --local-comm 1 --intra-cores 2 --reducers 8 --chunk 256 --splits 1 --wait 0 \
    > "/tmp/tilexr/admin/t3_diag5/r${r}.out" 2>&1 &
  pids+=($!)
done
rcs=()
for p in "${pids[@]}"; do wait "$p"; rcs+=($?); done
echo "RCS=${rcs[*]}"
grep -E "DIAG_|status|round=" /tmp/tilexr/admin/t3_diag5/r0.out | tail -n 25 || true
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
    r = subprocess.run(cmd, input=SH.encode("utf-8"), capture_output=True, timeout=90)
    print(json.dumps({
        "ok": r.returncode == 0,
        "out": r.stdout.decode("utf-8", "replace")[-6000:],
        "err": r.stderr.decode("utf-8", "replace")[-1000:],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
