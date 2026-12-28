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
for name in gs_cache_ablation_npu wgs_cache_ablation_npu; do
  bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
    -DMEGAMOE_CACHE_ABLATION \
    -mllvm -enable-hiipu-vf-loop-unroll \
    -mllvm -cce-aicore-dcpreload-args=false \
    -Wno-deprecated-declarations -std=c++20 \
    -I"$SRC_DIR/deep_gemm/include" \
    -I"$ADV_INC" \
    -c "$SRC_DIR/tests/megamoe_pooled/${name}.asc" \
    -o "$BUILD_DIR/${name}.rel.o"
  ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
    "$BUILD_DIR/${name}.rel.o" \
    -o "$BUILD_DIR/${name}.o"
  g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
    -I"$SRC_DIR/deep_gemm/include" \
    -I"$ACL_INC" \
    "$SRC_DIR/tests/megamoe_pooled/${name}_host.cpp" \
    -L"$ACL_LIB" -lascendcl -Wl,-rpath,"$ACL_LIB" \
    -o "$BUILD_DIR/${name}_host"
done
echo "===COMPILE_OK==="

rm -rf "$PROF_DIR"/*

echo "===MSPROF_GS_L2==="
msprof --output="$PROF_DIR/gs_l2" --aic-metrics=L2Cache --l2=on \
  --application="$BUILD_DIR/gs_cache_ablation_npu_host $BUILD_DIR/gs_cache_ablation_npu.o $DEV 2 3 1" \
  > "$PROF_DIR/gs_l2.log" 2>&1

echo "===MSPROF_GS_MEM==="
msprof --output="$PROF_DIR/gs_mem" --aic-metrics=Memory \
  --application="$BUILD_DIR/gs_cache_ablation_npu_host $BUILD_DIR/gs_cache_ablation_npu.o $DEV 2 3 1" \
  > "$PROF_DIR/gs_mem.log" 2>&1

echo "===MSPROF_WGS_L2==="
msprof --output="$PROF_DIR/wgs_l2" --aic-metrics=L2Cache --l2=on \
  --application="$BUILD_DIR/wgs_cache_ablation_npu_host $BUILD_DIR/wgs_cache_ablation_npu.o $DEV 2 3 1" \
  > "$PROF_DIR/wgs_l2.log" 2>&1

echo "===MSPROF_WGS_MEM==="
msprof --output="$PROF_DIR/wgs_mem" --aic-metrics=Memory \
  --application="$BUILD_DIR/wgs_cache_ablation_npu_host $BUILD_DIR/wgs_cache_ablation_npu.o $DEV 2 3 1" \
  > "$PROF_DIR/wgs_mem.log" 2>&1

echo "===PARSE_PMU==="
python3 - "$PROF_DIR" <<'PY'
import csv, glob, os, sys

prof_dir = sys.argv[1]
GS_IDS = ["GS-1a","GS-1b","GS-1c","GS-2a","GS-2b","GS-2c","GS-2d","GS-2e","GS-2f","GS-3a","GS-3b"]
WGS_IDS = ["WGS-1","WGS-2","WGS-3","WGS-4","WGS-5","WGS-6","WGS-7","WGS-8","WGS-9","WGS-10"]

def find_csvs(sub, pat):
    return sorted(glob.glob(os.path.join(prof_dir, sub, "**", pat), recursive=True))

def parse_float(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None

def load_op_rows(sub, kernel_name):
    files = find_csvs(sub, "op_summary_*.csv")
    if not files:
        print(f"  [WARN] no op_summary in {sub}; files={find_csvs(sub, '*.csv')[:8]}")
        return [], []
    with open(files[0], newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        cols = r.fieldnames or []
        rows = [row for row in r if kernel_name in (row.get("Op Name", "") or row.get("Task Type", "") or "")]
        if not rows:
            f.seek(0)
            r = csv.DictReader(f)
            all_rows = list(r)
            names = sorted(set(x.get("Op Name", "") for x in all_rows))[:12]
            print(f"  [WARN] kernel {kernel_name} not matched in {sub}; op_names={names}")
            return cols, []
        return cols, rows

def summarize_suite(title, sub_l2, sub_mem, kernel_name, case_ids, warmup=2, iters=3):
    print(f"\n================ {title} ================")
    per_case = warmup + iters
    n_cases = len(case_ids)

    l2_cols, l2_rows = load_op_rows(sub_l2, kernel_name)
    mem_cols, mem_rows = load_op_rows(sub_mem, kernel_name)

    # Also list any standalone l2_cache CSVs
    extra_l2 = find_csvs(sub_l2, "l2_cache*.csv")
    if extra_l2:
        print(f"  [INFO] extra l2_cache csv: {os.path.basename(extra_l2[0])}")

    def interesting_cols(cols):
        skip = {"Model ID", "Task ID", "Stream ID", "Infer ID", "Op Name", "OP State", "Task Type",
                "Task Start Time(us)", "Task Wait Time(us)", "Block Dim", "Mix Block Dim",
                "HF32 Eligible", "Input Shapes", "Input Data Types", "Input Formats",
                "Output Shapes", "Output Data Types", "Output Formats", "Context ID"}
        return [c for c in cols if c not in skip]

    l2_kcols = interesting_cols(l2_cols)
    mem_kcols = interesting_cols(mem_cols)
    print(f"  [L2  rows={len(l2_rows)} expected={n_cases*per_case}] cols={l2_kcols}")
    print(f"  [MEM rows={len(mem_rows)} expected={n_cases*per_case}] cols={mem_kcols}")

    def agg_rows(rows, kcols):
        if len(rows) == 0 or len(rows) % n_cases != 0:
            return None
        stride = len(rows) // n_cases
        # If mix kernel emits 2 rows per launch (aic+aiv), detect factor
        factor = stride // per_case if stride >= per_case and stride % per_case == 0 else 1
        out = []
        for ci in range(n_cases):
            chunk = rows[ci * stride : (ci + 1) * stride]
            # Drop first warmup*factor rows, average remaining iters*factor rows
            meas = chunk[warmup * factor :] if len(chunk) > warmup * factor else chunk
            agg = {}
            for col in kcols:
                vals = [parse_float(x.get(col)) for x in meas]
                vals = [v for v in vals if v is not None]
                if vals:
                    agg[col] = sum(vals) / len(vals)
            out.append(agg)
        return out

    l2_agg = agg_rows(l2_rows, l2_kcols)
    mem_agg = agg_rows(mem_rows, mem_kcols)

    # Print L2 table
    if l2_agg:
        # Pick non-empty columns across cases
        active_l2 = [c for c in l2_kcols if any(c in d for d in l2_agg)]
        print("\n  --- L2Cache PMU (mean over 3 measured iters) ---")
        print("  CASE   | " + " | ".join(active_l2))
        for cid, d in zip(case_ids, l2_agg):
            vals = [f"{d[c]:.4g}" if c in d else "-" for c in active_l2]
            print(f"  {cid:<6s} | " + " | ".join(vals))

    # Print Memory table
    if mem_agg:
        active_mem = [c for c in mem_kcols if any(c in d for d in mem_agg)]
        print("\n  --- Memory/Bandwidth PMU (mean over 3 measured iters) ---")
        print("  CASE   | " + " | ".join(active_mem))
        for cid, d in zip(case_ids, mem_agg):
            vals = [f"{d[c]:.4g}" if c in d else "-" for c in active_mem]
            print(f"  {cid:<6s} | " + " | ".join(vals))

    # Also dump extra l2_cache_*.csv summary if present and non-empty
    if extra_l2:
        with open(extra_l2[0], newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            ecols = r.fieldnames or []
            erows = [x for x in r if kernel_name in (x.get("Op Name", "") or "")]
            print(f"\n  [l2_cache.csv rows={len(erows)}] cols={ecols}")
            if erows and len(erows) % n_cases == 0:
                stride = len(erows) // n_cases
                factor = stride // per_case if stride >= per_case and stride % per_case == 0 else 1
                num_cols = [c for c in ecols if c not in ("Op Name", "Task Type", "Stream Id", "Task Id", "Context Id")]
                print("  CASE   | " + " | ".join(num_cols))
                for ci, cid in enumerate(case_ids):
                    chunk = erows[ci * stride : (ci + 1) * stride]
                    meas = chunk[warmup * factor :] if len(chunk) > warmup * factor else chunk
                    vals = []
                    for c in num_cols:
                        vs = [parse_float(x.get(c)) for x in meas]
                        vs = [v for v in vs if v is not None]
                        vals.append(f"{sum(vs)/len(vs):.4g}" if vs else "-")
                    print(f"  {cid:<6s} | " + " | ".join(vals))

summarize_suite("G+S (11 cases)", "gs_l2", "gs_mem", "ablation_gs_concurrent", GS_IDS)
summarize_suite("W+G+S (10 cases)", "wgs_l2", "wgs_mem", "ablation_wgs_concurrent", WGS_IDS)
PY

sleep 1
echo ""
echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|Process id" | head -n 3 || true
echo "===PMU_ALL_DONE==="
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


def run_ssh(ssh_bin: str, host: str, pw: str, remote_cmd: str, stdin_bytes: bytes | None = None, timeout: int = 420):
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
    src_tar = here / "src.tar.gz"
    ov_tar = here / "pmu_overlay.tar.gz"
    if not src_tar.is_file() or not ov_tar.is_file():
        fail(f"missing tarballs in {here}")

    work_dir = "/tmp/tilexr/d00943142/pmu_lingqu"
    r1 = run_ssh(
        ssh_bin, host, pw,
        f"set -e; rm -rf {work_dir}/src; mkdir -p {work_dir}/src; tar -xzf - -C {work_dir}/src; echo SRC_OK",
        stdin_bytes=src_tar.read_bytes(),
        timeout=60,
    )
    if r1.returncode != 0 or b"SRC_OK" not in r1.stdout:
        fail(f"src upload rc={r1.returncode} err={r1.stderr.decode('utf-8','replace')[-600:]}")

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
        f"cat > {work_dir}/run_pmu.sh && bash {work_dir}/run_pmu.sh {work_dir} {dev}",
        stdin_bytes=REMOTE_SCRIPT.encode("utf-8"),
        timeout=420,
    )
    out = clean(r3.stdout.decode("utf-8", errors="replace"))
    err = clean(r3.stderr.decode("utf-8", errors="replace"))
    if r3.returncode != 0:
        fail(f"run rc={r3.returncode}\nERR:\n{err[-1800:]}\nOUT:\n{out[-1800:]}")
    print(out[:60000])


if __name__ == "__main__":
    main()
