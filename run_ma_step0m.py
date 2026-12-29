#!/usr/bin/env python3
"""Build Step 0r on worker-0 CPU, poll every 5s until no active NPU benchmark runs (only train_keepalive.py allowed), then run Step 0r (~8s)."""

from __future__ import annotations

import io
import pathlib
import re
import subprocess
import sys
import tarfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31116"
ENTRY_USER = "root"
KEY_PAIR = "public_huabei3_fp8"

TRIALS = 5
WIN_USER = "admin"
JOB_TAG = "c5a942b9"
MAX_WAIT_S = 600


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def find_key() -> pathlib.Path | None:
    for d in (
        pathlib.Path.home() / ".ssh",
        pathlib.Path.home() / "AppData" / "Local" / "CrossZone" / "credentials",
        pathlib.Path.home(),
    ):
        if not d.exists():
            continue
        for p in sorted(d.glob(f"{KEY_PAIR}*")):
            if p.is_file() and not p.name.endswith(".pub"):
                return p
    return None


def make_tar_bytes(repo_root: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel_dir in ("ascend_a5_mem_microbench", "deep_gemm_inc"):
            base = repo_root / rel_dir
            for p in sorted(base.rglob("*")):
                if p.is_file() and "results" not in p.parts and "__pycache__" not in p.parts:
                    arc = p.relative_to(repo_root).as_posix()
                    data = p.read_bytes()
                    if p.suffix in (".sh", ".py", ".hpp", ".cpp", ".asc", ".md"):
                        data = data.replace(b"\r\n", b"\n")
                    ti = tarfile.TarInfo(name=arc)
                    ti.size = len(data)
                    ti.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                    tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> int:
    key_file = find_key()
    if key_file is None:
        print("KEY_NOT_FOUND", file=sys.stderr)
        return 2

    entry_ssh = [
        "ssh", "-T",
        "-i", str(key_file),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30",
        "-o", "StrictHostKeyChecking=no",
        "-p", ENTRY_PORT,
        f"{ENTRY_USER}@{ENTRY_HOST}",
    ]

    build_src = f"/tmp/tilexr/{WIN_USER}/ma-job-{JOB_TAG}/src"
    local_run_dir = f"/tmp/tilexr/{WIN_USER}/ma-job-{JOB_TAG}/run"
    nfs_run_dir = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/a5_mem_bench_{JOB_TAG}"

    # 1) Upload source tree via tar|ssh (CPU only, zero NPU impact)
    tar_bytes = make_tar_bytes(REPO_ROOT)
    r_up = subprocess.run(
        entry_ssh + [f"rm -rf '{build_src}' && mkdir -p '{build_src}' && tar -xzf - -C '{build_src}' && echo UPLOAD_OK"],
        input=tar_bytes, capture_output=True, timeout=90,
    )
    up_so = clean(r_up.stdout.decode("utf-8", "ignore"))
    up_se = clean(r_up.stderr.decode("utf-8", "ignore"))
    if r_up.returncode != 0 or "UPLOAD_OK" not in up_so:
        print(f"UPLOAD_FAILED rc={r_up.returncode}\n{up_se[-1200:]}\n{up_so[-800:]}", file=sys.stderr)
        return 3

    # 2) Build binary on worker-0 CPU (zero NPU impact)
    build_cmd = rf"""set -euo pipefail
echo "=== BEGIN_BUILD ==="
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd '{build_src}/ascend_a5_mem_microbench'
chmod +x build.sh
./build.sh '{local_run_dir}' '{build_src}/deep_gemm_inc'
mkdir -p '{nfs_run_dir}'
echo "=== BUILD_OK ==="
"""
    r_bld = subprocess.run(entry_ssh + ["bash -s"], input=build_cmd.encode("utf-8"), capture_output=True, timeout=180)
    bld_so = clean(r_bld.stdout.decode("utf-8", "ignore"))
    bld_se = clean(r_bld.stderr.decode("utf-8", "ignore"))
    if r_bld.returncode != 0 or "=== BUILD_OK ===" not in bld_so:
        print(f"BUILD_FAILED rc={r_bld.returncode}\n{bld_se[-2000:]}\n{bld_so[-2000:]}", file=sys.stderr)
        return 4

    # 3) Poll every 5s (up to MAX_WAIT_S) until worker-0 has an idle/keepalive-only NPU and zero active benchmarks, then run Step 0r
    poll_and_run = (
        r"""set -euo pipefail
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi

python3 - '__LOCAL_RUN__' '__NFS_RUN__' __TRIALS__ __MAX_WAIT__ <<'PY'"""
        + r"""
import os, pathlib, re, subprocess, sys, time

local_run = pathlib.Path(sys.argv[1])
nfs_run = pathlib.Path(sys.argv[2])
trials = int(sys.argv[3])
max_wait = int(sys.argv[4])

def check_clean_dev():
    try:
        smi = subprocess.check_output(["npu-smi", "info"], text=True, stderr=subprocess.STDOUT, timeout=15)
    except Exception as e:
        return None, f"smi_err:{e}"

    try:
        ps = subprocess.check_output(["ps", "-eo", "pid,cmd"], text=True, stderr=subprocess.STDOUT, timeout=10)
    except Exception as e:
        return None, f"ps_err:{e}"

    active_other = []
    for ln in ps.splitlines():
        if any(k in ln for k in ("deepep_combine", "perf_v6", "combine_distrib", "mem_microbench_host")):
            active_other.append(ln.strip()[:100])
    if active_other:
        return None, f"active_bench:{len(active_other)}:{active_other[0][:60]}"

    procs = {i: [] for i in range(8)}
    pat = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|")
    for ln in smi.splitlines():
        m = pat.match(ln.strip())
        if m:
            nid = int(m.group(1))
            pid = int(m.group(2))
            pname = m.group(3).strip()
            mem = int(m.group(4))
            cmdline = ""
            try:
                cmdline = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore").strip()
            except Exception:
                cmdline = pname
            if nid in procs:
                procs[nid].append((pid, pname, mem, cmdline))

    for nid in (7, 6, 5, 4, 3, 2, 1, 0):
        plist = procs[nid]
        if not plist:
            return nid, "pure_idle"
        if all(("train_keepalive.py" in cmd and mem <= 600) for (_, _, mem, cmd) in plist):
            return nid, "keepalive_only"

    busy_desc = ";".join(f"d{k}:{[p[1] for p in v]}" for k, v in procs.items() if v)
    return None, f"all_busy:{busy_desc[:140]}"

t0 = time.monotonic()
consec = 0
chosen_dev = None
chosen_reason = ""
last_reason = ""
checks = 0

while True:
    checks += 1
    dev, reason = check_clean_dev()
    last_reason = reason
    if dev is not None:
        consec += 1
        chosen_dev = dev
        chosen_reason = reason
        if consec >= 2:
            break
    else:
        consec = 0
        chosen_dev = None
    elapsed = time.monotonic() - t0
    if elapsed >= max_wait:
        print(f"=== STATUS=POLL_TIMEOUT waited={elapsed:.1f}s checks={checks} last={last_reason} ===")
        sys.exit(0)
    time.sleep(5.0)

waited = time.monotonic() - t0
print(f"=== STATUS=READY host={os.uname().nodename} dev={chosen_dev} mode={chosen_reason} waited={waited:.1f}s ===")

for sub in ("board", "memory"):
    try:
        o = subprocess.check_output(["npu-smi", "info", "-t", sub, "-i", str(chosen_dev)], text=True, stderr=subprocess.STDOUT, timeout=10)
        for ln in o.splitlines():
            if any(k in ln for k in ("Chip Name", "Chip Version", "Product Name", "Firmware", "Software", "HBM Capacity", "HBM Clock")):
                print(ln.strip())
    except Exception:
        pass

t_run0 = time.monotonic()
p = subprocess.run(
    [str(local_run / "mem_microbench_host"), str(local_run / "mem_microbench.o"), str(chosen_dev), "--step", "0m", "--trials", str(trials)],
    cwd=str(local_run), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
)
t_run_s = time.monotonic() - t_run0

post_dev, post_reason = check_clean_dev()
print(f"=== RUN_DONE rc={p.returncode} elapsed={t_run_s:.2f}s post_clean={post_dev is not None}({post_reason}) ===")
if p.returncode != 0:
    print("RUN_STDERR:", p.stderr[-1500:], file=sys.stderr)
    sys.exit(p.returncode)

csv_path = local_run / "step0m.csv"
csv_path.write_text(p.stdout, encoding="utf-8")
(nfs_run / "step0m.csv").write_text(p.stdout, encoding="utf-8")
print("=== CSV_BEGIN ===")
print(p.stdout.strip())
print("=== CSV_END ===")
PY
"""
    ).replace("__LOCAL_RUN__", local_run_dir).replace("__NFS_RUN__", nfs_run_dir).replace("__TRIALS__", str(TRIALS)).replace("__MAX_WAIT__", str(MAX_WAIT_S))
    r_run = subprocess.run(entry_ssh + ["bash -s"], input=poll_and_run.encode("utf-8"), capture_output=True, timeout=MAX_WAIT_S + 240)
    so = clean(r_run.stdout.decode("utf-8", "ignore"))
    se = clean(r_run.stderr.decode("utf-8", "ignore"))
    if r_run.returncode != 0:
        print(f"STEP0M_FAILED rc={r_run.returncode}\nSTDERR={se[-1500:]}\nSTDOUT={so[-2000:]}", file=sys.stderr)
        return 5

    idx = so.find("=== STATUS=")
    print(so[idx:] if idx >= 0 else so[-40000:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
