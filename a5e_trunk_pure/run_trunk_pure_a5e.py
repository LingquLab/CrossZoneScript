#!/usr/bin/env python3
"""Run 18-case Main-Trunk Scheduler Pure-Compute Ablation + msprof (L2Cache & Memory)
on the target ModelArts a5-e job (non-destructive: only uses a completely idle NPU)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

JOB_TEXT = r"""
作业ID
44c9ad1a-a667-4a18-8a25-532fdde1d670
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:32228
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
8
worker-0: 12.16.41.135
worker-1: 12.16.13.70
worker-2: 12.16.33.159
worker-3: 12.16.60.27
worker-4: 12.16.35.252
worker-5: 12.16.61.210
worker-6: 12.16.12.94
worker-7: 12.16.62.207
"""

IDLE_PROBE_CMD = r"""python3 - <<'PY'
import glob, json, os, subprocess

def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return -1, "", str(e)

devs = []
for p in sorted(glob.glob("/dev/davinci[0-9]*")):
    idx = p.split("davinci")[-1]
    if idx.isdigit():
        devs.append(int(idx))
devs.sort()

idle = []
busy = {}
for d in devs:
    rc, out, err = run(f"npu-smi info -t proc-mem -i {d}", timeout=10)
    txt = out + "\n" + err
    if "No process in device" in txt or "No running processes" in txt:
        idle.append(d)
    else:
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.strip().startswith("+") and not ln.strip().startswith("=")]
        busy[str(d)] = lines[:6]

_, smi_out, _ = run("npu-smi info", timeout=15)
_, ps_out, _ = run("ps -eo pid,ppid,etime,cmd | grep -E 'python|train|clock|bench' | grep -v grep | head -n 12", timeout=10)
print("__IDLE_PROBE__" + json.dumps({
    "hostname": os.uname().nodename,
    "devs": devs,
    "idle": idle,
    "busy": busy,
    "ps_sample": ps_out.splitlines()[:10],
}, ensure_ascii=False))
PY
"""

REMOTE_BENCH_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="$1"
DEV="$2"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build"
PROF_DIR="$WORK_DIR/msprof_out"
mkdir -p "$BUILD_DIR" "$PROF_DIR"

# Re-verify target NPU is completely idle (never kill or touch running workloads)
if ! npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -Eq "No process in device|No running processes"; then
  echo "TARGET_NPU_BECAME_BUSY dev=$DEV" >&2
  npu-smi info -t proc-mem -i "$DEV" >&2 || true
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
export ASCEND_CACHE_PATH="$WORK_DIR/jit_cache"
export PYTHONPYCACHEPREFIX="$WORK_DIR/pycache"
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

echo "===ENV=== host=$(hostname) dev=$DEV AH=$AH ADV_INC=$ADV_INC"
echo "===HW_INFO==="
npu-smi info -t board -i "$DEV" 2>&1 | grep -E "NPU Name|Chip Name|Chip Version|Software Version|Firmware Version|Product Name" || true
npu-smi info -t memory -i "$DEV" 2>&1 | grep -E "HBM Capacity|HBM Usage|DDR Capacity" || true
npu-smi info -t common -i "$DEV" 2>&1 | grep -E "Aicore Freq|Aicore Count|Temperature|Power" || true
bisheng --version 2>&1 | head -n 2 || true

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
    headers = []
    for f in find_csvs(sub, "op_summary_*.csv"):
        with open(f, newline="", encoding="utf-8", errors="replace") as fp:
            rdr = csv.DictReader(fp)
            if not headers and rdr.fieldnames:
                headers = list(rdr.fieldnames)
            for r in rdr:
                op = (r.get("OP Type") or r.get("Op Name") or "").strip()
                if "ablation_trunk_unified" in op:
                    rows.append(r)
    return rows, headers

l2_rows, l2_hdr = load_rows("l2")
mem_rows, mem_hdr = load_rows("mem")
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
    print("L2 headers:", [h for h in l2_hdr if "l2" in h.lower() or "dur" in h.lower()][:25])
    print("MEM headers:", [h for h in mem_hdr if "bw" in h.lower() or "mem" in h.lower()][:25])
PY

sleep 1
echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|No running|Process id" | head -n 3 || true
echo "===TRUNK_PURE_DONE==="
"""


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", "", s)


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean_text(msg)[:2800] + "\n")
    sys.exit(rc)


def strip_banner(out: str) -> str:
    idx = out.find("__IDLE_PROBE__")
    if idx >= 0:
        return out[idx:]
    idx2 = out.find("===ENV===")
    if idx2 >= 0:
        return out[idx2:]
    return out


def ssh_exec(
    ssh_bin: str,
    key_file: Path,
    entry: dict,
    target_host: str | None,
    target_port: int | None,
    cmd: str,
    stdin_bytes: bytes | None = None,
    timeout: int = 480,
) -> subprocess.CompletedProcess:
    null_dev = "NUL" if os.name == "nt" else "/dev/null"
    base_opts = [
        "-i", str(key_file),
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", f"UserKnownHostsFile={null_dev}",
        "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    if target_host is None:
        argv = [
            ssh_bin,
            *base_opts,
            "-p", str(entry["port"]),
            f"{entry['user']}@{entry['host']}",
            cmd,
        ]
    else:
        proxy_cmd = (
            f'"{ssh_bin}" -i "{key_file}" -p {entry["port"]} '
            f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile={null_dev} '
            f'-o ConnectTimeout=15 -W %h:%p {entry["user"]}@{entry["host"]}'
        )
        argv = [
            ssh_bin,
            *base_opts,
            "-p", str(target_port),
            "-o", f"ProxyCommand={proxy_cmd}",
            f"root@{target_host}",
            cmd,
        ]
    return subprocess.run(
        argv,
        input=stdin_bytes if stdin_bytes is not None else b"",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    entry = parsed["entry"]
    extra_dirs = [Path.home() / ".ssh", Path.home(), Path.cwd()]
    key_file = ma.find_private_key(parsed["key_pair"], extra_dirs)
    if key_file is None:
        fail(f"Private key matching {parsed['key_pair']!r} not found in {[str(d) for d in extra_dirs]}", 2)

    ssh_bin = ma.find_openssh_tool("ssh")
    if not ssh_bin:
        fail("OpenSSH ssh binary not found", 2)

    src_tar = SCRIPT_DIR / "trunk_pure_src.tar.gz"
    if not src_tar.is_file():
        fail(f"Missing source tarball {src_tar}", 2)

    # 1. Fast read-only idle NPU check on worker-0 first
    selected_worker = None
    selected_dev = None
    target_host = None
    target_port = None

    p0 = ssh_exec(ssh_bin, key_file, entry, None, None, IDLE_PROBE_CMD, timeout=60)
    out0 = clean_text(p0.stdout.decode("utf-8", errors="replace"))
    w0_info = None
    if "__IDLE_PROBE__" in out0:
        line = out0.split("__IDLE_PROBE__", 1)[1].splitlines()[0]
        try:
            w0_info = json.loads(line)
        except Exception:
            w0_info = None

    if w0_info and w0_info.get("idle"):
        selected_worker = "worker-0"
        selected_dev = int(w0_info["idle"][0])
    else:
        # Probe all 8 workers (read-only) to see if any worker has a completely idle NPU
        res = ma.run_remote(
            parsed=parsed,
            key_file=key_file,
            port_range=(30000, 30200),
            fallback_end=31000,
            exec_cmd=IDLE_PROBE_CMD,
            selected_workers=None,
            timeout=90,
        )
        summary = []
        for w in res.get("workers", []):
            stdout = clean_text(w.get("stdout") or "")
            info = None
            if "__IDLE_PROBE__" in stdout:
                try:
                    info = json.loads(stdout.split("__IDLE_PROBE__", 1)[1].splitlines()[0])
                except Exception:
                    info = None
            summary.append({
                "name": w.get("name"),
                "ssh_target": w.get("ssh_target"),
                "ssh_port": w.get("ssh_port"),
                "ok": w.get("ok"),
                "idle": info.get("idle") if info else [],
                "busy_count": len(info.get("busy", {})) if info else -1,
                "ps_sample": info.get("ps_sample", [])[:4] if info else [],
            })
            if selected_worker is None and w.get("ok") and info and info.get("idle"):
                selected_worker = w.get("name")
                selected_dev = int(info["idle"][0])
                if selected_worker != "worker-0":
                    target_host = w.get("ssh_target")
                    target_port = int(w.get("ssh_port"))

        if selected_worker is None:
            print("===NO_IDLE_NPU_ON_ANY_WORKER===")
            print(clean_text(json.dumps({
                "job_id": parsed.get("job_id"),
                "w0_probe": w0_info,
                "workers": summary,
            }, ensure_ascii=False, indent=2)))
            return 0

    work_dir = "/tmp/tilexr/hapi-dhp/44c9ad1a_trunk_pure"

    # 2. Stream source tarball via SSH stdin (immune to ModelArts stdout banner)
    up = ssh_exec(
        ssh_bin, key_file, entry, target_host, target_port,
        f"set -e; rm -rf {work_dir}/src; mkdir -p {work_dir}/src; tar -xzf - -C {work_dir}/src; echo UPLOAD_OK",
        stdin_bytes=src_tar.read_bytes(),
        timeout=90,
    )
    up_out = clean_text(up.stdout.decode("utf-8", errors="replace"))
    up_err = clean_text(up.stderr.decode("utf-8", errors="replace"))
    if up.returncode != 0 or "UPLOAD_OK" not in up_out:
        fail(f"upload failed worker={selected_worker} rc={up.returncode} err={up_err[-800:]} out={up_out[-400:]}")

    # 3. Upload and execute remote benchmark + msprof script
    run = ssh_exec(
        ssh_bin, key_file, entry, target_host, target_port,
        f"cat > {work_dir}/run_trunk_pure.sh && bash {work_dir}/run_trunk_pure.sh {work_dir} {selected_dev}",
        stdin_bytes=REMOTE_BENCH_SCRIPT.encode("utf-8"),
        timeout=540,
    )
    run_out = clean_text(run.stdout.decode("utf-8", errors="replace"))
    run_err = clean_text(run.stderr.decode("utf-8", errors="replace"))
    if run.returncode != 0:
        fail(f"bench failed worker={selected_worker} dev={selected_dev} rc={run.returncode}\nERR:\n{run_err[-1800:]}\nOUT:\n{run_out[-1200:]}")

    body = strip_banner(run_out)
    print(f"===TARGET=== worker={selected_worker} dev={selected_dev} job_id={parsed.get('job_id')}")
    print(body[:55000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
