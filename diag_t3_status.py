#!/usr/bin/env python3
"""Print exact localStatus/returnStatus values on T3 failure on worker-12."""

import json
import shlex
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
echo "W12_BUSY=$BUSY"
if [ "$BUSY" != "0" ]; then
  echo "SKIP_BUSY"
  exit 0
fi

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH

# Temporarily patch pipeline_integration.h in a /tmp copy or check via a quick diagnostic binary
# Even simpler: copy repo tests/moonep_combine_ht/pipeline_integration.h, compile just tilexr_combine_ht_test in /tmp build, then restore!
REPO=/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e
BLD=/tmp/tilexr/admin/build_34ce94e_noprof
HDR="$REPO/tests/moonep_combine_ht/pipeline_integration.h"
cp "$HDR" /tmp/tilexr/admin/pipeline_integration.h.bak

python3 - <<'PY'
from pathlib import Path
p = Path("/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e/tests/moonep_combine_ht/pipeline_integration.h")
s = p.read_text()
old = 'for (uint32_t slot = 0; slot < slots; ++slot) Require(values[slot * stride] == 0, "pipeline stage status");'
new = 'for (uint32_t slot = 0; slot < slots; ++slot) if (values[slot * stride] != 0) { std::fprintf(stderr, "DIAG rank=%u slots=%u stride=%u slot=%u val=%u (0x%x)\\n", c.rank, slots, stride, slot, values[slot * stride], values[slot * stride]); Require(false, "pipeline stage status"); }'
assert old in s, "old not found"
p.write_text(s.replace(old, new, 1))
PY

ninja -C "$BLD" -j 32 tilexr_combine_ht_test
mv /tmp/tilexr/admin/pipeline_integration.h.bak "$HDR"

BIN="$BLD/src/moonep/combine_ht/tilexr_combine_ht_test"
export LD_LIBRARY_PATH="$BLD/src/ep/combine_ht:$BLD/src/diagnostics:$BLD/src/comm:/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/lib64:${LD_LIBRARY_PATH:-}"
export TILEXR_COMM_ID=127.0.0.1:29721
export TILEXR_ENABLE_UDMA=1
ROUTES=/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8

rm -rf /tmp/tilexr/admin/t3_diag_out && mkdir -p /tmp/tilexr/admin/t3_diag_out
pids=()
for r in 0 1 2 3 4 5 6 7; do
  timeout 35 "$BIN" --mode local-pipeline --world 64 --rank $r --device $r --domain 209 \
    --tokens 8192 --hidden 7168 --topk 6 --experts 256 --iterations 1 --verify all \
    --routes "$ROUTES" --local-comm 1 --intra-cores 2 --reducers 8 --chunk 256 --splits 1 --wait 0 \
    > "/tmp/tilexr/admin/t3_diag_out/r${r}.out" 2>&1 &
  pids+=($!)
done
for p in "${pids[@]}"; do wait "$p" || true; done
for r in 0 1 2 3 4 5 6 7; do
  echo "===RANK $r==="
  grep -E "DIAG|status|error|pass|round=" "/tmp/tilexr/admin/t3_diag_out/r${r}.out" | tail -n 10 || true
done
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
        "out": r.stdout.decode("utf-8", "replace")[-8000:],
        "err": r.stderr.decode("utf-8", "replace")[-1000:],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
