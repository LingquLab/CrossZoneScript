#!/usr/bin/env python3
"""Apply patch to tilexr_clock_34ce94e copy, build on worker-12, verify host contract, T3 single-case, and T1 --gather-fuse-so 0 vs 1."""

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


def run_w12(key_path, script_text, timeout=300):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    w12_cmd = f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {W12_IP} bash -s"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        w12_cmd,
    ]
    return subprocess.run(cmd, input=script_text.encode("utf-8"), capture_output=True, timeout=timeout)


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    patch_text = (SCRIPT_DIR / "fix_t3_and_gather_fuse_so.patch").read_text(encoding="utf-8").replace("\r\n", "\n")

    # Apply patch to a clean /tmp source copy? Even faster: apply to /mnt/sfsturbo/.../repos/tilexr_clock_34ce94e_fix, build in /tmp/tilexr/admin/build_34ce94e_fix
    sh = f"""
set -euo pipefail
SRC_BASE=/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e
SRC=/tmp/tilexr/admin/src_34ce94e_fix
BLD=/tmp/tilexr/admin/build_34ce94e_fix
INST=/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix

rm -rf "$SRC" "$BLD"
cp -a "$SRC_BASE" "$SRC"
cat <<'PATCH_EOF' | (cd "$SRC" && git apply --ignore-whitespace -)
{patch_text}
PATCH_EOF

set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true
set -u
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH

cmake -S "$SRC" -B "$BLD" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DTILEXR_BUILD_UNITEST=OFF \
  -DTILEXR_BUILD_EP=OFF \
  -DTILEXR_BUILD_EP_COMBINE_HT=ON \
  -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF \
  -DTILEXR_ENABLE_PROFILING=OFF \
  -DBUILD_TESTING=ON \
  -DCMAKE_INSTALL_PREFIX="${{INST}}.tmp" > /tmp/tilexr/admin/cmake_fix.log 2>&1 || {{ tail -n 40 /tmp/tilexr/admin/cmake_fix.log; exit 1; }}

ninja -C "$BLD" -j 64 > /tmp/tilexr/admin/ninja_fix.log 2>&1 || {{ tail -n 50 /tmp/tilexr/admin/ninja_fix.log; exit 1; }}
rm -rf "${{INST}}.tmp"
cmake --install "$BLD" --prefix "${{INST}}.tmp" >/dev/null
cp -f "$SRC/tests/moonep_combine_ht/tilexr_combine_ht_acl.json" "${{INST}}.tmp/bin/" 2>/dev/null || true
rm -rf "$INST" && mv "${{INST}}.tmp" "$INST"

export LD_LIBRARY_PATH="$INST/lib64:${{LD_LIBRARY_PATH:-}}"
"$INST/bin/tilexr_combine_ht_test" --mode host
echo "HOST_CONTRACT=PASS"
sha256sum "$INST/bin/tilexr_combine_ht_test"

BUSY=$(for d in 0 1 2 3 4 5 6 7; do npu-smi info -t proc-mem -i $d | grep -c "Process id" || true; done | awk '{{s+=$1}} END {{print s+0}}')
echo "W12_BUSY=$BUSY"
if [ "$BUSY" != "0" ]; then
  echo "SKIP_NPU_BUSY"
  exit 0
fi

ROUTES=/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8
export TILEXR_ENABLE_UDMA=1

run_8rank() {{
  local label="$1"; shift
  local port="$1"; shift
  export TILEXR_COMM_ID="127.0.0.1:$port"
  local outd="/tmp/tilexr/admin/ver_$label"
  rm -rf "$outd" && mkdir -p "$outd"
  local pids=()
  for r in 0 1 2 3 4 5 6 7; do
    timeout 40 "$INST/bin/tilexr_combine_ht_test" --world 64 --rank $r --device $r --domain 209 \
      --tokens 8192 --hidden 7168 --topk 6 --experts 256 --routes "$ROUTES" --local-comm 1 "$@" \
      > "$outd/r${{r}}.out" 2>&1 &
    pids+=($!)
  done
  local fail=0
  for p in "${{pids[@]}}"; do wait "$p" || fail=1; done
  echo "===CASE:$label fail=$fail==="
  grep -E "round=|status|error" "$outd/r0.out" | tail -n 10 || true
  return $fail
}}

# 1. Verify T3 single-case (specs.size()==1, NO --batch-cases!)
run_8rank "T3_single" 29801 --mode local-pipeline --iterations 5 --verify all --intra-cores 2 --reducers 8 --chunk 256 --splits 1 --wait 0
# 2. Verify T1 intra1-chunk256 with --gather-fuse-so 0 vs 1 (--verify all)
run_8rank "T1_fuse0" 29811 --mode send --iterations 8 --verify all --intra-cores 1 --reduce-begin 0 --chunk 256 --splits 1 --wait 0 --gather-fuse-so 0
run_8rank "T1_fuse1" 29821 --mode send --iterations 8 --verify all --intra-cores 1 --reduce-begin 0 --chunk 256 --splits 1 --wait 0 --gather-fuse-so 1
"""
    r = run_w12(key_path, sh, timeout=300)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    print(json.dumps({"ok": r.returncode == 0, "rc": r.returncode, "out": out[-8000:], "err": err[-1500:]}, ensure_ascii=False))
    return 0 if r.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
