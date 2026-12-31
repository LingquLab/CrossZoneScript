#!/usr/bin/env python3
"""Run Step 0rev on ModelArts job 359c3b01 (8 * a5-e, CANN 9.2.2) on a strictly pure-idle NPU."""

from __future__ import annotations

import io
import pathlib
import re
import subprocess
import sys
import tarfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "32364"
ENTRY_USER = "root"
KEY_PAIR = "public_huabei3_fp8"
WIN_USER = "admin"
JOB_TAG = "359c3b01"
TRIALS = 7


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)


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

    # 1) Upload source tree to worker-0 local /tmp (zero NPU impact)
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

    # 2) Build on worker-0 CPU & inspect writable NFS + find strictly pure-idle NPU (worker-0 first, else worker-1..7)
    remote_bash = (
        r"""set -euo pipefail
echo "=== BEGIN_BUILD ==="
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd '__BUILD_SRC__/ascend_a5_mem_microbench'
chmod +x build.sh
./build.sh '__LOCAL_RUN__' '__BUILD_SRC__/deep_gemm_inc' >&2
echo "=== BUILD_OK ==="

python3 - '__LOCAL_RUN__' '__WIN_USER__' '__JOB_TAG__' '__TRIALS__' <<'PY'
import os, pathlib, re, shutil, subprocess, sys

local_run = pathlib.Path(sys.argv[1])
win_user = sys.argv[2]
job_tag = sys.argv[3]
trials = int(sys.argv[4])

def parse_idle_devs(smi_text: str):
    all_devs = []
    busy = set()
    in_proc = False
    for ln in smi_text.splitlines():
        if "Process id" in ln and "Process name" in ln:
            in_proc = True
            continue
        if not in_proc:
            m = re.match(r"^\|\s*(\d+)\s*\|?\s*Ascend", ln)
            if m:
                all_devs.append(int(m.group(1)))
        else:
            m = re.match(r"^\|\s*(\d+)\b.*\|\s*(\d+)\s*\|", ln)
            if m:
                busy.add(int(m.group(1)))
    return all_devs, [d for d in all_devs if d not in busy]

def find_nfs_mount():
    out = subprocess.check_output(["df", "-Th"], text=True, errors="replace")
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) >= 7 and parts[1] in ("nfs", "nfs4"):
            mp = parts[6]
            if os.access(mp, os.W_OK):
                return mp
    return None

smi0 = subprocess.check_output(["npu-smi", "info"], text=True, errors="replace")
all0, idle0 = parse_idle_devs(smi0)
print(f"=== WORKER0_SCAN host={os.uname().nodename} all={all0} pure_idle={idle0} ===")

target_worker = "local"
chosen_dev = idle0[0] if idle0 else None

if chosen_dev is None:
    peers = []
    ssh_cfg = pathlib.Path("/root/.ssh/config")
    if ssh_cfg.exists():
        for ln in ssh_cfg.read_text(errors="ignore").splitlines():
            m = re.match(r"^\s*Host\s+(ma-w[1-7])\b", ln)
            if m:
                peers.append(m.group(1))
    if not peers:
        peers = ["12.16.12.170", "12.16.49.73", "12.16.39.232", "12.16.13.232", "12.16.51.50", "12.16.52.67", "12.16.41.113"]
    for peer in peers:
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=no"]
        if not peer.startswith("ma-w"):
            cmd += ["-p", "2222"]
        cmd += [peer, "npu-smi info"]
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=15)
        if r.returncode == 0:
            al, idl = parse_idle_devs(r.stdout)
            print(f"PEER_SCAN peer={peer} all={al} pure_idle={idl}")
            if idl:
                target_worker = peer
                chosen_dev = idl[0]
                break

if chosen_dev is None:
    print("NO_PURE_IDLE_NPU_ACROSS_ALL_WORKERS")
    sys.exit(0)

nfs = find_nfs_mount()
run_bin_dir = local_run
nfs_run_dir = None
if nfs:
    nfs_run_dir = pathlib.Path(nfs) / "tilexr" / "workspaces" / win_user / "runs" / f"a5_mem_bench_{job_tag}"
    nfs_run_dir.mkdir(parents=True, exist_ok=True)
    if target_worker != "local":
        for fn in ("mem_microbench.o", "mem_microbench_host"):
            tmp = nfs_run_dir / f"{fn}.tmp"
            shutil.copy2(local_run / fn, tmp)
            tmp.replace(nfs_run_dir / fn)
        run_bin_dir = nfs_run_dir

env_snippet = '''
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
'''

run_script = env_snippet + f'''
set -euo pipefail
echo "=== HW_ENV ==="
echo "WORKER={target_worker} HOST=$(hostname) IDLE_DEV={chosen_dev}"
npu-smi info -t board -i {chosen_dev} 2>&1 | grep -iE "Chip|Firmware|Software|Product" || true
npu-smi info -t memory -i {chosen_dev} 2>&1 | grep -iE "HBM|Clock|Capacity|Bandwidth|DDR" | head -n 12 || true
npu-smi info -t common -i {chosen_dev} 2>&1 | grep -iE "HBM|Freq|Aicore" | head -n 12 || true
sha256sum '{run_bin_dir}/mem_microbench.o' '{run_bin_dir}/mem_microbench_host'
echo "=== STEP0REV_OUT ==="
'{run_bin_dir}/mem_microbench_host' '{run_bin_dir}/mem_microbench.o' {chosen_dev} --step 0rev --trials {trials}
'''

if target_worker == "local":
    rr = subprocess.run(["bash", "-s"], input=run_script, capture_output=True, text=True, errors="replace", timeout=240)
else:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=no"]
    if not target_worker.startswith("ma-w"):
        cmd += ["-p", "2222"]
    cmd += [target_worker, "bash -s"]
    rr = subprocess.run(cmd, input=run_script, capture_output=True, text=True, errors="replace", timeout=240)

if rr.returncode != 0:
    print(f"RUN_FAILED rc={rr.returncode}\nSTDERR:\n{rr.stderr[-1500:]}\nSTDOUT:\n{rr.stdout[-1500:]}", file=sys.stderr)
    sys.exit(rr.returncode)

if nfs_run_dir:
    (nfs_run_dir / "step0rev.txt").write_text(rr.stdout, encoding="utf-8")
print(rr.stdout)
PY
"""
        .replace("__BUILD_SRC__", build_src)
        .replace("__LOCAL_RUN__", local_run_dir)
        .replace("__WIN_USER__", WIN_USER)
        .replace("__JOB_TAG__", JOB_TAG)
        .replace("__TRIALS__", str(TRIALS))
    )

    r_run = subprocess.run(entry_ssh + ["bash -s"], input=remote_bash.encode("utf-8"), capture_output=True, timeout=330)
    so = clean(r_run.stdout.decode("utf-8", "ignore"))
    se = clean(r_run.stderr.decode("utf-8", "ignore"))
    if r_run.returncode != 0:
        print(f"REMOTE_RC={r_run.returncode}\nSTDERR:\n{se[-2000:]}\nSTDOUT:\n{so[-2000:]}", file=sys.stderr)
        return r_run.returncode
    idx = so.find("=== WORKER0_SCAN")
    out = so[idx:] if idx >= 0 else so
    print(out[:14500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
