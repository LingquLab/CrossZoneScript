#!/usr/bin/env python3
"""Run 17-case Full-Slot vs 2-Slot/3-Slot Ring ablation + msprof on an idle ModelArts a5-e NPU."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "modelarts"))

import modelarts_workers as mw  # noqa: E402

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub("", s)


def resolve_key(parsed: dict) -> Path:
    key_pair = parsed.get("key_pair")
    if not key_pair:
        raise RuntimeError("No key_pair found in job_text")
    home = Path.home()
    dirs = [home / ".ssh", home / "Downloads", home / "Desktop", home / "Documents"]
    found = mw.find_private_key(key_pair, [d for d in dirs if d.is_dir()])
    if found is None:
        raise RuntimeError(f"Private key matching {key_pair!r} not found")
    return found


REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
WORK="/tmp/megamoe_ring_ablation"
SRC="$WORK/src"
BUILD="$WORK/build"
PROF="$WORK/msprof_out"
mkdir -p "$BUILD" "$PROF"

# Find first strictly idle NPU on this node
DEV=""
for d in 0 1 2 3 4 5 6 7; do
  if [ -e "/dev/davinci$d" ] && npu-smi info -t proc-mem -i "$d" 2>&1 | grep -Eq "No process in device|No running processes"; then
    DEV="$d"
    break
  fi
done
if [ -z "$DEV" ]; then
  echo "NO_IDLE_NPU_ON_TARGET" >&2
  exit 4
fi

set +u
for env_sh in \
  /usr/local/Ascend/cann-9.2.2/set_env.sh \
  /usr/local/Ascend/ascend-toolkit/set_env.sh \
  /usr/local/Ascend/cann/set_env.sh; do
  if [ -f "$env_sh" ]; then
    source "$env_sh"
    break
  fi
done
set -u
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
export ASCEND_CACHE_PATH="$WORK/jit_cache"
export PYTHONPYCACHEPREFIX="$WORK/pycache"
mkdir -p "$ASCEND_CACHE_PATH" "$PYTHONPYCACHEPREFIX"

AH="${ASCEND_HOME_PATH:-${ASCEND_TOOLKIT_HOME:-/usr/local/Ascend/cann-9.2.2}}"
ADV_INC=""
for cand in "$AH/aarch64-linux/asc/include/adv_api" "$AH/asc/include/adv_api" "$AH/include/adv_api"; do
  if [ -d "$cand" ]; then ADV_INC="$cand"; break; fi
done
ACL_INC=""
for cand in "$AH/include" "$AH/aarch64-linux/include"; do
  if [ -f "$cand/acl/acl.h" ]; then ACL_INC="$cand"; break; fi
done
ACL_LIB=""
for cand in "$AH/lib64" "$AH/aarch64-linux/lib64"; do
  if [ -f "$cand/libascendcl.so" ]; then ACL_LIB="$cand"; break; fi
done

echo "===ENV=== host=$(hostname) dev=$DEV AH=$AH"
npu-smi info -t board -i "$DEV" 2>/dev/null | grep -E "Product Name|NPU Name|Chip Name|Chip Version|Firmware Version" | head -n 6 || true

echo "===COMPILE==="
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -DMEGAMOE_CACHE_ABLATION \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  --cce-disable-vf-stack-reserved-ubuf \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$SRC/deep_gemm/include" \
  -I"$ADV_INC" \
  -c "$SRC/tests/megamoe_pooled/trunk_pure_ablation_npu.asc" \
  -o "$BUILD/trunk_pure_ablation_npu.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD/trunk_pure_ablation_npu.rel.o" \
  -o "$BUILD/trunk_pure_ablation_npu.o"

g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
  -I"$SRC/deep_gemm/include" \
  -I"$ACL_INC" \
  "$SRC/tests/megamoe_pooled/ring_ablation_npu_host.cpp" \
  -L"$ACL_LIB" -lascendcl -ldl -Wl,-rpath,"$ACL_LIB" \
  -o "$BUILD/ring_ablation_npu_host"
echo "===COMPILE_OK==="

echo "===RUN_TIMING_AND_TRACE==="
"$BUILD/ring_ablation_npu_host" "$BUILD/trunk_pure_ablation_npu.o" "$DEV" 10 30 5

echo ""
echo "===MSPROF_L2==="
rm -rf "$PROF"/*
msprof --output="$PROF/l2" --aic-metrics=L2Cache --l2=on \
  --application="$BUILD/ring_ablation_npu_host $BUILD/trunk_pure_ablation_npu.o $DEV 2 3 0" \
  > "$PROF/l2.log" 2>&1

echo "===MSPROF_MEM==="
msprof --output="$PROF/mem" --aic-metrics=Memory \
  --application="$BUILD/ring_ablation_npu_host $BUILD/trunk_pure_ablation_npu.o $DEV 2 3 0" \
  > "$PROF/mem.log" 2>&1

echo "===PARSE_PMU==="
python3 - "$PROF" <<'PARSE_EOF'
import csv, glob, os, sys

prof_dir = sys.argv[1]
CASE_IDS = [
    "G-def", "W-full6", "W-ring2", "W-ring3",
    "WG-full6", "WG-ring2", "WG-ring3", "WG-ring2-auto",
    "WGS-full6-orig", "WGS-full6-p737", "WGS-full6-scat",
    "WGS-ring2-orig", "WGS-ring2-scat", "WGS-ring2-zn",
    "WGS-ring2-auto", "WGS-ring3-scat", "WGS-ring2-gudrop",
]

def find_csvs(sub, pat):
    return sorted(glob.glob(os.path.join(prof_dir, sub, "**", pat), recursive=True))

def pf(v):
    if v is None: return None
    s = str(v).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"): return None
    try: return float(s)
    except ValueError: return None

def load_rows(sub):
    rows = []
    for f in find_csvs(sub, "op_summary_*.csv"):
        with open(f, newline="", encoding="utf-8", errors="replace") as fp:
            for r in csv.DictReader(fp):
                op = (r.get("OP Type") or r.get("Op Name") or "").strip()
                if "ablation_trunk_unified" in op:
                    rows.append(r)
    return rows

l2_rows = load_rows("l2")
mem_rows = load_rows("mem")
print(f"PMU rows: l2={len(l2_rows)} mem={len(mem_rows)} expected={len(CASE_IDS)*5}")

def avg_col(chunk, col):
    vs = [pf(r.get(col)) for r in chunk]
    vs = [v for v in vs if v is not None]
    return sum(vs) / len(vs) if vs else 0.0

if len(l2_rows) == len(CASE_IDS) * 5 and len(mem_rows) == len(CASE_IDS) * 5:
    print(f"  {'ID':<16s} | {'Dur':>6s} | {'AIC_Hit%':>8s} | {'AIC_RHit':>8s} | {'AIC_RVic':>8s} | {'AIC_WVic':>8s} | {'AIV_RHit':>8s} | {'AIV_WHit':>8s} | {'AIV_WVic':>8s} | {'AIC_R':>7s} | {'AIC_W':>7s} | {'AIV_R':>7s} | {'AIV_W':>7s}")
    print("  -----------------+--------+----------+----------+----------+----------+----------+----------+----------+---------+---------+---------+--------")
    for idx, cid in enumerate(CASE_IDS):
        l2m = l2_rows[idx * 5 + 2 : idx * 5 + 5]
        mmm = mem_rows[idx * 5 + 2 : idx * 5 + 5]
        dur = avg_col(l2m, "Task Duration(us)")
        rh = avg_col(l2m, "aic_read_local_l2_hit")
        rm = avg_col(l2m, "aic_read_local_l2_miss")
        rv = avg_col(l2m, "aic_read_local_l2_victim")
        wv = avg_col(l2m, "aic_write_local_l2_victim")
        vh = avg_col(l2m, "aiv_read_local_l2_hit")
        vwh = avg_col(l2m, "aiv_write_local_l2_hit")
        vwv = avg_col(l2m, "aiv_write_local_l2_victim")
        tot_r = rh + rm + rv
        hit_pct = (100.0 * rh / tot_r) if tot_r > 0 else 0.0
        ar = avg_col(mmm, "aic_main_mem_read_bw(GB/s)")
        aw = avg_col(mmm, "aic_main_mem_write_bw(GB/s)")
        vr = avg_col(mmm, "aiv_main_mem_read_bw(GB/s)")
        vw = avg_col(mmm, "aiv_main_mem_write_bw(GB/s)")
        print(f"  {cid:<16s} | {dur:6.1f} | {hit_pct:7.2f}% | {rh/1e6:7.2f}M | {rv/1e6:7.2f}M | {wv/1e3:7.1f}K | {vh/1e3:7.1f}K | {vwh/1e3:7.1f}K | {vwv/1e3:7.1f}K | {ar:7.1f} | {aw:7.1f} | {vr:7.1f} | {vw:7.1f}")
else:
    print("PMU row count mismatch")
PARSE_EOF

sleep 1
echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|No running|Process id" | head -n 3 || true
echo "===DONE==="
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    cli_args = ap.parse_args()
    args = json.loads(Path(cli_args.args_file).read_text(encoding="utf-8"))

    parsed = mw.parse_job_text(args.get("job_text", ""))
    entry = parsed.get("entry")
    if not entry:
        sys.stderr.write("Missing ssh:// entry in job_text\n")
        return 2

    key_file = resolve_key(parsed)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    base_ssh = [
        ssh_bin,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-o", f"UserKnownHostsFile={null_dev}",
        "-o", "LogLevel=ERROR",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
    ]

    target_host = args.get("target_host")
    target_port = int(args.get("target_port", 2222))

    # 1. Stream src.tgz over stdin to worker-0 (or hop to target_host via worker-0's internal SSH key!)
    src_tgz = SCRIPT_DIR / "src.tgz"
    if not src_tgz.is_file():
        sys.stderr.write(f"Missing src.tgz at {src_tgz}\n")
        return 2

    if target_host:
        hop = f"ssh -p {target_port} -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@{target_host}"
        unpack_cmd = (
            f"{hop} 'set -e; rm -rf /tmp/megamoe_ring_ablation && mkdir -p /tmp/megamoe_ring_ablation "
            f"&& tar -xzf - -C /tmp/megamoe_ring_ablation && echo __UNPACK_OK__'"
        )
        run_cmd = f"{hop} 'bash -s'"
    else:
        unpack_cmd = "set -e; rm -rf /tmp/megamoe_ring_ablation && mkdir -p /tmp/megamoe_ring_ablation && tar -xzf - -C /tmp/megamoe_ring_ablation && echo __UNPACK_OK__"
        run_cmd = "bash -s"

    with open(src_tgz, "rb") as f_in:
        up = subprocess.run([*base_ssh, unpack_cmd], stdin=f_in, capture_output=True, timeout=120)
    if up.returncode != 0 or b"__UNPACK_OK__" not in up.stdout:
        err = clean_text(up.stderr.decode("utf-8", errors="replace"))[-2000:]
        sys.stderr.write(f"Upload failed rc={up.returncode}: {err}\n")
        return 1

    # 2. Run remote LF bash script via stdin
    script_bytes = REMOTE_SCRIPT.replace("\r\n", "\n").encode("utf-8")
    run_proc = subprocess.run(
        [*base_ssh, run_cmd],
        input=script_bytes,
        capture_output=True,
        timeout=int(args.get("timeout", 480)),
    )
    out = clean_text(run_proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(run_proc.stderr.decode("utf-8", errors="replace"))
    idx = out.find("===ENV===")
    if idx >= 0:
        out = out[idx:]

    if run_proc.returncode != 0:
        msg = f"Remote run failed rc={run_proc.returncode}\n---STDERR---\n{err[-1500:]}\n---STDOUT_TAIL---\n{out[-1200:]}"
        sys.stderr.write(clean_text(msg)[:2800] + "\n")
        return run_proc.returncode

    sys.stdout.write(out[:60000])
    if not out.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
