#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="$1"
DEV="$2"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build"
PROF_DIR="$WORK_DIR/msprof_out"
mkdir -p "$BUILD_DIR" "$PROF_DIR"

if ! npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -q "No process in device"; then
  DEV=""
  for d in 0 1 2 3 4 5 6 7; do
    if npu-smi info -t proc-mem -i "$d" 2>&1 | grep -q "No process in device"; then
      DEV="$d"
      break
    fi
  done
  if [ -z "$DEV" ]; then
    echo "NO_IDLE_NPU" >&2
    exit 4
  fi
fi

set +u
if [ -f /usr/local/Ascend/cann-9.2.0/set_env.sh ]; then
  source /usr/local/Ascend/cann-9.2.0/set_env.sh
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
set -u
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
AH="${ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.0}"
ADV_INC="$AH/aarch64-linux/asc/include/adv_api"
[ -d "$ADV_INC" ] || ADV_INC="$AH/asc/include/adv_api"
ACL_INC="$AH/include"
[ -f "$ACL_INC/acl/acl.h" ] || ACL_INC="$AH/aarch64-linux/include"
ACL_LIB="$AH/lib64"
[ -f "$ACL_LIB/libascendcl.so" ] || ACL_LIB="$AH/aarch64-linux/lib64"

echo "===ENV=== host=$(hostname) dev=$DEV AH=$AH"
echo "===COMPILE_START==="
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -DMEGAMOE_CACHE_ABLATION \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"$ADV_INC" \
  -c "$SRC_DIR/tests/megamoe_pooled/trunk_pure_ablation_npu.asc" \
  -o "$BUILD_DIR/trunk_pure_ablation_npu.rel.o"
ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD_DIR/trunk_pure_ablation_npu.rel.o" \
  -o "$BUILD_DIR/trunk_pure_ablation_npu.o"
g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"$ACL_INC" \
  "$SRC_DIR/tests/megamoe_pooled/trunk_pure_ablation_npu_host.cpp" \
  -L"$ACL_LIB" -lascendcl -Wl,-rpath,"$ACL_LIB" \
  -o "$BUILD_DIR/trunk_pure_ablation_npu_host"
echo "===COMPILE_OK==="

echo "===CLEAN_TIMING_AND_PURE==="
"$BUILD_DIR/trunk_pure_ablation_npu_host" "$BUILD_DIR/trunk_pure_ablation_npu.o" "$DEV" 10 30 5

echo ""
echo "===MSPROF_L2==="
rm -rf "$PROF_DIR"/*
msprof --output="$PROF_DIR/l2" --aic-metrics=L2Cache --l2=on \
  --application="$BUILD_DIR/trunk_pure_ablation_npu_host $BUILD_DIR/trunk_pure_ablation_npu.o $DEV 2 3 0" \
  > "$PROF_DIR/l2.log" 2>&1

echo "===MSPROF_MEM==="
msprof --output="$PROF_DIR/mem" --aic-metrics=Memory \
  --application="$BUILD_DIR/trunk_pure_ablation_npu_host $BUILD_DIR/trunk_pure_ablation_npu.o $DEV 2 3 0" \
  > "$PROF_DIR/mem.log" 2>&1

echo "===PARSE_PMU==="
python3 - "$PROF_DIR" <<'PY'
import csv, glob, os, sys

prof_dir = sys.argv[1]
CASE_IDS = [
    "W-orig","W-scat","W-nac",
    "S-orig","S-scat","S-nak",
    "G-def","G-zn","G-wnak",
    "GS-orig","GS-scat","GS-zn","GS-gnzn",
    "WGS-orig","WGS-scat","WGS-nac","WGS-p737","WGS-p737n",
]

def find_csvs(sub, pat):
    return sorted(glob.glob(os.path.join(prof_dir, sub, "**", pat), recursive=True))

def pf(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None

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
    print(f"  {'ID':<9s} | {'Dur':>6s} | {'AIC_Hit%':>8s} | {'AIC_RHit':>8s} | {'AIC_RVic':>8s} | {'AIC_WVic':>8s} | {'AIV_RHit':>8s} | {'AIV_WHit':>8s} | {'AIV_WVic':>8s} | {'AIC_R':>7s} | {'AIC_W':>7s} | {'AIV_R':>7s} | {'AIV_W':>7s}")
    print("  ----------+--------+----------+----------+----------+----------+----------+----------+----------+---------+---------+---------+--------")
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
        print(f"  {cid:<9s} | {dur:6.1f} | {hit_pct:7.2f}% | {rh/1e6:7.2f}M | {rv/1e6:7.2f}M | {wv/1e3:7.1f}K | {vh/1e3:7.1f}K | {vwh/1e3:7.1f}K | {vwv/1e3:7.1f}K | {ar:7.1f} | {aw:7.1f} | {vr:7.1f} | {vw:7.1f}")
else:
    print("PMU row count mismatch")
PY

sleep 1
echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|Process id" | head -n 3 || true
echo "===TRUNK_PURE_DONE==="
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def parse_args() -> tuple[str, str, str]:
    p = argparse.ArgumentParser()
    p.add_argument("--args-file", default="")
    p.add_argument("--host", default="")
    p.add_argument("--dev", default="0")
    p.add_argument("--pw", default="")
    ns, _ = p.parse_known_args()
    host, dev, pw = ns.host, ns.dev, ns.pw
    if ns.args_file and Path(ns.args_file).is_file():
        obj = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        host = host or str(obj.get("host", ""))
        dev = str(obj.get("dev", dev))
        pw = pw or str(obj.get("pw", ""))
    if not host or not pw:
        fail(f"missing host/pw args; argv={sys.argv[1:]}")
    return host, dev, pw


def run_ssh(ssh_bin: str, host: str, pw: str, remote_cmd: str, stdin_bytes: bytes | None = None, timeout: int = 480):
    is_msys = ("git" in ssh_bin.lower() and "usr" in ssh_bin.lower())
    suffix = ".sh" if is_msys else ".bat"
    fd, ask = tempfile.mkstemp(prefix="ask_", suffix=suffix)
    try:
        with os.fdopen(fd, "w", newline="\n" if is_msys else "\r\n") as f:
            if is_msys:
                f.write('#!/bin/sh\nprintf "%s\\n" "$ASK_PW"\n')
            else:
                f.write("@echo off\necho %ASK_PW%\n")
        os.chmod(ask, 0o700)
        env = os.environ.copy()
        env["SSH_ASKPASS"] = ask.replace("\\", "/") if is_msys else ask
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = "dummy:0"
        env["ASK_PW"] = pw
        null_dev = "NUL" if os.name == "nt" else "/dev/null"
        cmd = [
            ssh_bin,
            "-o", "StrictHostKeyChecking=no",
            "-o", f"UserKnownHostsFile={null_dev}",
            "-o", "ConnectTimeout=10",
            "-o", "PubkeyAuthentication=no",
            "-o", "PreferredAuthentications=password,keyboard-interactive",
            f"root@{host}",
            remote_cmd,
        ]
        return subprocess.run(
            cmd,
            env=env,
            input=stdin_bytes if stdin_bytes is not None else b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    finally:
        try:
            os.unlink(ask)
        except OSError:
            pass


def main() -> None:
    host, dev, pw = parse_args()
    ssh_bin = shutil.which("ssh") or "ssh"
    here = Path(__file__).resolve().parent
    ov_tar = here / "trunk_pure_overlay.tar.gz"
    if not ov_tar.is_file():
        fail(f"missing {ov_tar}")

    work_dir = "/tmp/tilexr/d00943142/trunk_pure_lingqu"
    r0 = run_ssh(
        ssh_bin, host, pw,
        f"set -e; mkdir -p {work_dir}; rm -rf {work_dir}/src; cp -a /tmp/tilexr/d00943142/static_ablation_lingqu/src {work_dir}/src; echo COPIED",
        timeout=60,
    )
    if r0.returncode != 0 or b"COPIED" not in r0.stdout:
        fail(f"prep rc={r0.returncode} err={r0.stderr.decode('utf-8','replace')[-600:]}")

    r2 = run_ssh(
        ssh_bin, host, pw,
        f"set -e; tar -xzf - -C {work_dir}/src; echo OV_OK",
        stdin_bytes=ov_tar.read_bytes(),
        timeout=60,
    )
    if r2.returncode != 0 or b"OV_OK" not in r2.stdout:
        fail(f"overlay upload rc={r2.returncode} err={r2.stderr.decode('utf-8','replace')[-600:]}")

    r3 = run_ssh(
        ssh_bin, host, pw,
        f"cat > {work_dir}/run_trunk_pure.sh && bash {work_dir}/run_trunk_pure.sh {work_dir} {dev}",
        stdin_bytes=REMOTE_SCRIPT.encode("utf-8"),
        timeout=480,
    )
    out = clean(r3.stdout.decode("utf-8", errors="replace"))
    err = clean(r3.stderr.decode("utf-8", errors="replace"))
    if r3.returncode != 0:
        fail(f"run rc={r3.returncode}\nERR:\n{err[-1800:]}\nOUT:\n{out[-1800:]}")
    print(out[:50000])


if __name__ == "__main__":
    main()
