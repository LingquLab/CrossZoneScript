#!/usr/bin/env python3
"""Print all localStatus[0..9], returnStatus[0..7], and readyOffset per chunk on T3 failure."""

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
if [ "$BUSY" != "0" ]; then echo "SKIP_BUSY=$BUSY"; exit 0; fi

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH

REPO=/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e
BLD=/tmp/tilexr/admin/build_34ce94e_noprof
HDR="$REPO/tests/moonep_combine_ht/pipeline_integration.h"
cp "$HDR" /tmp/tilexr/admin/pipeline_integration.h.bak

python3 - <<'PY'
from pathlib import Path
p = Path("/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e/tests/moonep_combine_ht/pipeline_integration.h")
s = p.read_text()
old = 'if (runProducers) {\n                    checkStatuses(localStatus, IntraCores(c), 1);'
new = '''if (runProducers) {
                    {
                        std::vector<uint32_t> ls(localStatus.bytes / 4);
                        localStatus.Download(ls.data());
                        std::vector<int64_t> rd(layout.send.reducerCount * TileXREpHt::ReadyStride(layout.send) / 8);
                        aclrtMemcpy(rd.data(), rd.size() * 8, static_cast<uint8_t *>(b.workspace) + layout.send.readyOffset, rd.size() * 8, ACL_MEMCPY_DEVICE_TO_HOST);
                        if (c.rank == 0) {
                            std::fprintf(stderr, "DIAG_LS:");
                            for (uint32_t i = 0; i < IntraCores(c) + c.reduce_core_count; ++i) std::fprintf(stderr, " [%u]=%u", i, ls[i]);
                            std::fprintf(stderr, "\\nDIAG_READY_R0:");
                            uint32_t stride64 = TileXREpHt::ReadyStride(layout.send) / 8;
                            for (uint32_t ch = 0; ch < layout.send.chunks; ++ch) {
                                int cnt = 0;
                                for (uint32_t r = 0; r < layout.send.reducerCount; ++r)
                                    if (rd[r * stride64 + TileXREpHt::LocalReturnStage(layout.send, ch)] == magic) ++cnt;
                                if (cnt != int(layout.send.reducerCount)) std::fprintf(stderr, " ch%u=%d/%u", ch, cnt, layout.send.reducerCount);
                            }
                            std::fprintf(stderr, " (groups=%u chunks=%u localGrp=%u reserved=%u)\\n", layout.send.groups, layout.send.chunks, TileXREpHt::LocalReturnGroup(layout.send), layout.local.reserved);
                        }
                    }
                    checkStatuses(localStatus, IntraCores(c), 1);'''
assert old in s, "old not found"
p.write_text(s.replace(old, new, 1))
PY

ninja -C "$BLD" -j 32 tilexr_combine_ht_test >/dev/null
mv /tmp/tilexr/admin/pipeline_integration.h.bak "$HDR"

BIN="$BLD/src/moonep/combine_ht/tilexr_combine_ht_test"
export LD_LIBRARY_PATH="$BLD/src/ep/combine_ht:$BLD/src/diagnostics:$BLD/src/comm:/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof/lib64:${LD_LIBRARY_PATH:-}"
export TILEXR_COMM_ID=127.0.0.1:29731
export TILEXR_ENABLE_UDMA=1
ROUTES=/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8

rm -rf /tmp/tilexr/admin/t3_diag2 && mkdir -p /tmp/tilexr/admin/t3_diag2
pids=()
for r in 0 1 2 3 4 5 6 7; do
  timeout 35 "$BIN" --mode local-pipeline --world 64 --rank $r --device $r --domain 209 \
    --tokens 8192 --hidden 7168 --topk 6 --experts 256 --iterations 1 --verify all \
    --routes "$ROUTES" --local-comm 1 --intra-cores 2 --reducers 8 --chunk 256 --splits 1 --wait 0 \
    > "/tmp/tilexr/admin/t3_diag2/r${r}.out" 2>&1 &
  pids+=($!)
done
for p in "${pids[@]}"; do wait "$p" || true; done
grep -E "DIAG_|status|round=" /tmp/tilexr/admin/t3_diag2/r0.out || true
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
