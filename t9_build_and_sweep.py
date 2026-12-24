#!/usr/bin/env python3
"""Sync TileXR branch to ModelArts SFS Turbo, build+distribute, wait for idle/train.py,
run EP64 T9 + 64-core sweep + detailed profiling on top configs, and restore train.py."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

KEY = r"C:\Users\z00813871\.ssh\public_huabei3_fp8.pem"
ENTRY_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31586"
REPO_URL = "https://github.com/LingquLab/TileXR.git"
DEFAULT_BRANCH = "bench/t7-ep64-clock-9e2917e9"
DEFAULT_COMMIT = "074f32cdf932b336bfe7b3f47dc0f771d5d63f90"


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def ssh_cmd():
    return [
        "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6",
        "-p", ENTRY_PORT, "-i", KEY, ENTRY_HOST,
    ]


def run_remote_bash(script: str, timeout: int = 1800):
    p = subprocess.run(
        ssh_cmd() + ["bash -s"],
        input=script.replace("\r\n", "\n").encode("utf-8"),
        capture_output=True,
        timeout=timeout,
    )
    return p.returncode, clean(p.stdout.decode("utf-8", errors="replace")), clean(p.stderr.decode("utf-8", errors="replace"))


def sync_repo_to_remote(branch: str, commit: str, remote_repo: str):
    rc, out, _ = run_remote_bash(f"cat {remote_repo}/.synced_commit 2>/dev/null || true\n", timeout=30)
    if rc == 0 and commit in out:
        return {"synced": False, "reason": "already_at_commit", "commit": commit}

    local_cache = Path.cwd() / "tilexr_cache"
    if not (local_cache / ".git").exists():
        subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", "--branch", branch, REPO_URL, str(local_cache)],
            check=True, capture_output=True, timeout=180,
        )
    else:
        subprocess.run(
            ["git", "-C", str(local_cache), "fetch", "--depth", "1", "origin", branch],
            check=True, capture_output=True, timeout=120,
        )
        subprocess.run(
            ["git", "-C", str(local_cache), "checkout", "--force", "FETCH_HEAD"],
            check=True, capture_output=True, timeout=60,
        )
    actual_sha = subprocess.check_output(
        ["git", "-C", str(local_cache), "rev-parse", "HEAD"], text=True, timeout=30
    ).strip()
    if commit and actual_sha != commit:
        subprocess.run(["git", "-C", str(local_cache), "fetch", "--depth", "1", "origin", commit],
                       check=True, capture_output=True, timeout=120)
        subprocess.run(["git", "-C", str(local_cache), "checkout", "--force", commit],
                       check=True, capture_output=True, timeout=60)
        actual_sha = commit

    subprocess.run(
        ["git", "-C", str(local_cache), "submodule", "update", "--init", "--depth", "1",
         "3rdparty/picojson", "3rdparty/spdlog"],
        check=True, capture_output=True, timeout=120,
    )

    stage = f"{remote_repo}_stage"
    tar_path = Path(tempfile.gettempdir()) / f"tilexr_{actual_sha[:10]}.tar.gz"
    exclude = {".git", "build", "dist", "__pycache__", "tilelang-ascend", "op-simulator"}

    def filt(ti: tarfile.TarInfo):
        parts = Path(ti.name).parts
        if any(p in exclude for p in parts):
            return None
        return ti

    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(local_cache, arcname=".", filter=filt)

    remote_unpack = (
        f"rm -rf {stage} && mkdir -p {stage} && tar -xzf - -C {stage} "
        f"&& echo '{actual_sha}' > {stage}/.synced_commit "
        f"&& rm -rf {remote_repo}_old "
        f"&& ( [ ! -d {remote_repo} ] || mv {remote_repo} {remote_repo}_old ) "
        f"&& mv {stage} {remote_repo} && rm -rf {remote_repo}_old && echo UPLOAD_OK"
    )
    with tar_path.open("rb") as fh:
        p = subprocess.run(ssh_cmd() + [remote_unpack], stdin=fh, capture_output=True, timeout=300)
    try:
        tar_path.unlink()
    except OSError:
        pass
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    if p.returncode != 0 or "UPLOAD_OK" not in out:
        raise RuntimeError(f"upload failed rc={p.returncode}: {err[-500:]}")
    return {"synced": True, "commit": actual_sha}


REMOTE_CLUSTER_RUNNER = r'''#!/usr/bin/env python3
import csv
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

REPO = Path(sys.argv[1])
INSTALL_SHARED = Path(sys.argv[2])
LOCAL_DIST = Path(sys.argv[3])
RUN_DIR = Path(sys.argv[4])
TAG = sys.argv[5]
COMMIT = sys.argv[6]
MAX_WAIT = int(sys.argv[7])

TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_PY = f"{TRAIN_DIR}/train.py"
TRAIN_PYTHON = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
REF_ROUTES = Path("/mnt/sfsturbo/tilexr/workspaces/c00996840/runs/ep32_64_eval/routes/routes_ep64.u8")

WORKER_IPS = {
    "ma-w0": "10.129.111.86", "ma-w1": "10.129.111.26", "ma-w2": "10.129.109.119", "ma-w3": "10.129.111.34",
    "ma-w4": "10.129.104.48", "ma-w5": "10.129.107.113", "ma-w6": "10.129.107.81", "ma-w7": "10.129.110.216",
    "ma-w8": "10.129.110.35", "ma-w9": "10.129.111.111", "ma-w10": "10.129.108.192", "ma-w11": "10.129.111.151",
    "ma-w12": "10.129.111.95", "ma-w13": "10.129.107.164", "ma-w14": "10.129.107.34", "ma-w15": "10.129.104.41",
}
SP_A_PREF = ["ma-w4", "ma-w5", "ma-w6", "ma-w7", "ma-w3", "ma-w1", "ma-w0", "ma-w2"]
SP_B_PREF = ["ma-w12", "ma-w13", "ma-w14", "ma-w15", "ma-w11", "ma-w10", "ma-w9", "ma-w8"]

DATA_BYTES = 8192 * 6 * 7168 * 2  # bs * k * H * sizeof(bf16) = 704,643,072


def check_worker_status(w):
    script = r"""
busy_lines=$(npu-smi info 2>/dev/null | awk -F"|" '/Process id/{f=1;next} f && NF>=6 && $2 ~ /[0-9]/ {gsub(/ /,"",$3); gsub(/ /,"",$6); if ($3 ~ /^[0-9]+$/) print $3; else if ($6 ~ /^[0-9]+$/) print $6}')
if [ -z "$busy_lines" ]; then
  echo "IDLE"
  exit 0
fi
non_train=0
train_cnt=0
for pid in $busy_lines; do
  cmd=$(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null || ps -p "$pid" -o args= 2>/dev/null || echo "UNKNOWN")
  case "$cmd" in
    *train.py*) train_cnt=$((train_cnt + 1)) ;;
    *) non_train=$((non_train + 1)) ;;
  esac
done
if [ "$non_train" -eq 0 ]; then
  echo "ONLY_TRAIN:$train_cnt"
else
  echo "BUSY_OTHER:$non_train:TRAIN:$train_cnt"
fi
"""
    try:
        p = subprocess.run(
            ["ssh", "-T", "-o", "ControlMaster=no", "-o", "ControlPath=none",
             "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", w, "bash -s"],
            input=script, capture_output=True, text=True, timeout=20,
        )
        lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        return lines[-1] if lines else f"SSH_ERR_{p.returncode}"
    except subprocess.TimeoutExpired:
        return "SSH_TIMEOUT"


def check_superpod(workers):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(workers)) as ex:
        res = list(ex.map(check_worker_status, workers))
    return dict(zip(workers, res))


def kill_train_on_workers(workers):
    from concurrent.futures import ThreadPoolExecutor
    def _kill(w):
        subprocess.run(
            ["ssh", "-n", "-o", "ControlMaster=no", "-o", "ControlPath=none",
             "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", w,
             "pkill -TERM -f 'synthetic-training-20261221T022447Z/train.py' 2>/dev/null || pkill -TERM -f 'train.py' 2>/dev/null || true; sleep 2; pkill -KILL -f 'train.py' 2>/dev/null || true"],
            capture_output=True, text=True, timeout=25,
        )
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(_kill, workers))


def restore_train_on_workers(workers):
    from concurrent.futures import ThreadPoolExecutor
    def _start(w):
        cmd = (
            f"cd {TRAIN_DIR} && "
            f"for r in 0 1 2 3 4 5 6 7; do "
            f"nohup {TRAIN_PYTHON} {TRAIN_PY} $r 3600 > {TRAIN_DIR}/rank$r.log 2>&1 < /dev/null & "
            f"done; sleep 2; ps -ef | grep '[t]rain.py' | wc -l"
        )
        p = subprocess.run(
            ["ssh", "-n", "-o", "ControlMaster=no", "-o", "ControlPath=none",
             "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", w, cmd],
            capture_output=True, text=True, timeout=30,
        )
        lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        return lines[-1] if lines else f"ERR_{p.returncode}"
    with ThreadPoolExecutor(max_workers=8) as ex:
        counts = list(ex.map(_start, workers))
    return dict(zip(workers, counts))


def make_custom_order_local_first(world=64):
    servers = world // 8
    return bytes(
        ((source // 8 + distance) % servers) * 8 + (source + local_offset) % 8
        for source in range(world)
        for local_offset in range(8)
        for distance in range(1, servers)
    )


def build_and_distribute():
    bin_shared = INSTALL_SHARED / "bin" / "tilexr_combine_ht_test"
    diag_kernel = INSTALL_SHARED / "lib64" / "tilexr" / "kernels" / "tilexr_diagnostics_op.o"
    stamp = INSTALL_SHARED / ".built_commit"
    if not (bin_shared.is_file() and diag_kernel.is_file() and stamp.is_file() and stamp.read_text().strip() == COMMIT):
        build_dir = Path(f"/tmp/tilexr/admin/build_{TAG}")
        stage_install = Path(f"{INSTALL_SHARED}_stage")
        cmd = f"""
set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
mkdir -p "{build_dir}"
cmake -S "{REPO}" -B "{build_dir}" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="{stage_install}" \
  -DBUILD_TESTING=ON \
  -DTILEXR_BUILD_TESTS=ON \
  -DTILEXR_BUILD_EP_COMBINE_HT=ON \
  -DTILEXR_BUILD_DIAGNOSTICS=ON \
  -DTILEXR_BUILD_RDMA=ON \
  -DTILEXR_ENABLE_PROFILING=ON \
  -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF \
  -DTILEXR_EP_COMBINE_HT_SST_FP32=OFF \
  -DTILEXR_EP_COMBINE_HT_SST_SPLIT_WRITES=OFF \
  -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT \
  -DTILEXR_BUILD_CCU_DEVICE=OFF \
  -DTILEXR_BUILD_COLLECTIVES=OFF \
  -DTILEXR_BUILD_ELASTIC_MEMORY=OFF \
  -DTILEXR_BUILD_EP=OFF \
  -DTILEXR_BUILD_MOONEP=OFF \
  -DTILEXR_BUILD_MOONEP_PLANNER=OFF \
  -DTILEXR_BUILD_RELAY=OFF \
  -DTILEXR_BUILD_UNITEST=OFF \
  -DTILEXR_PROFILING_BUILD_EXAMPLES=OFF \
  -DTILEXR_PROFILING_BUILD_TESTS=OFF
cmake --build "{build_dir}" --target tilexr_combine_ht_test -j 64
rm -rf "{stage_install}"
mkdir -p "{stage_install}/bin" "{stage_install}/lib64/tilexr/kernels"
cp -f "{build_dir}/src/moonep/combine_ht/tilexr_combine_ht_test" "{stage_install}/bin/tilexr_combine_ht_test"
cp -f "{build_dir}/src/moonep/combine_ht/tilexr_combine_ht_acl.json" "{stage_install}/bin/tilexr_combine_ht_acl.json"
find "{build_dir}/src" -maxdepth 4 -name "libtile*.so*" -exec cp -af -t "{stage_install}/lib64/" {{}} +
find "{build_dir}/src" -path "*/tilexr/kernels/*.o" -exec cp -af -t "{stage_install}/lib64/tilexr/kernels/" {{}} +
ls -la "{stage_install}/lib64/tilexr/kernels/"
echo "{COMMIT}" > "{stage_install}/.built_commit"
rm -rf "{INSTALL_SHARED}_old"
[ ! -d "{INSTALL_SHARED}" ] || mv "{INSTALL_SHARED}" "{INSTALL_SHARED}_old"
mv "{stage_install}" "{INSTALL_SHARED}"
rm -rf "{INSTALL_SHARED}_old"
LD_LIBRARY_PATH="{INSTALL_SHARED}/lib64:${{LD_LIBRARY_PATH:-}}" "{INSTALL_SHARED}/bin/tilexr_combine_ht_test" --mode host
"""
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            raise RuntimeError(f"build failed rc={p.returncode}\nSTDOUT:\n{p.stdout[-2000:]}\nSTDERR:\n{p.stderr[-2000:]}")

    from concurrent.futures import ThreadPoolExecutor
    def _dist(w):
        dcmd = (
            f"ls {INSTALL_SHARED}/bin >/dev/null 2>&1; "
            f"mkdir -p {LOCAL_DIST.parent} && rm -rf {LOCAL_DIST}_stage && "
            f"cp -a {INSTALL_SHARED} {LOCAL_DIST}_stage && "
            f"rm -rf {LOCAL_DIST}_old && "
            f"( [ ! -d {LOCAL_DIST} ] || mv {LOCAL_DIST} {LOCAL_DIST}_old ) && "
            f"mv {LOCAL_DIST}_stage {LOCAL_DIST} && rm -rf {LOCAL_DIST}_old && echo DIST_OK"
        )
        try:
            p = subprocess.run(
                ["ssh", "-n", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                 "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", w, dcmd],
                capture_output=True, text=True, timeout=60,
            )
            return p.returncode == 0 and "DIST_OK" in p.stdout
        except subprocess.TimeoutExpired:
            return False
    with ThreadPoolExecutor(max_workers=16) as ex:
        ok = dict(zip([f"ma-w{i}" for i in range(16)], ex.map(_dist, [f"ma-w{i}" for i in range(16)])))
    return ok


def wait_for_runnable_superpod():
    t0 = time.monotonic()
    last_states = {}
    all_workers = [f"ma-w{i}" for i in range(16)]
    while time.monotonic() - t0 < MAX_WAIT:
        st = check_superpod(all_workers)
        last_states = st
        a_ok = [w for w in SP_A_PREF if st.get(w) == "IDLE" or str(st.get(w, "")).startswith("ONLY_TRAIN")]
        b_ok = [w for w in SP_B_PREF if st.get(w) == "IDLE" or str(st.get(w, "")).startswith("ONLY_TRAIN")]
        if len(a_ok) >= 4 and len(b_ok) >= 4:
            chosen_a = sorted(a_ok[:4], key=lambda x: int(x.split("w")[1]))
            chosen_b = sorted(b_ok[:4], key=lambda x: int(x.split("w")[1]))
            chosen = chosen_a + chosen_b
            return "cross_sp_32_32", chosen, WORKER_IPS[chosen[0]], {w: st[w] for w in chosen}
        time.sleep(5)
    raise TimeoutError(f"Need 4 runnable in spA + 4 in spB within {MAX_WAIT}s: {last_states}")


def build_case_batches():
    def c(cid, intra, inter, reducers, ps, p0, p1, ded, final, chunk=1024, splits=1, visit=0, br=1):
        producers = intra + inter + reducers
        launch = producers + ded * final
        assert producers <= 64 and launch <= 64, cid
        units = inter * ps
        return {
            "id": cid, "intra": intra, "inter": inter, "reducers": reducers,
            "ps": ps, "p0": p0, "p1": p1, "ded": ded, "final": final,
            "chunk": chunk, "splits": splits, "visit": visit, "br": br,
            "launch_blocks": launch, "qp_six": units * p0, "qp_two": units * p1,
        }

    batch_16_16 = [
        # 8 Official T9 cases (chunk=1024, Natural)
        c("T9-g4-s8-r32-ded16",  4,  8, 32, 2, 1, 1, 1, 16),
        c("T9-g4-s8-r24-ded16",  4,  8, 24, 2, 1, 1, 1, 16),
        c("T9-g8-s8-r24-ded16",  8,  8, 24, 2, 1, 1, 1, 16),
        c("T9-g4-s16-r24-ded16", 4, 16, 24, 1, 1, 1, 1, 16),
        c("T9-g4-s8-r32-reuse",  4,  8, 32, 2, 1, 1, 0,  0),
        c("T9-g8-s8-r32-reuse",  8,  8, 32, 2, 1, 1, 0,  0),
        c("T9-g8-s16-r32-reuse", 8, 16, 32, 1, 1, 1, 0,  0),
        c("T9-g8-s16-r40-reuse64", 8, 16, 40, 1, 1, 1, 0, 0),
        # 64-core Dedicated candidates (16:16)
        c("D64-g8-s8-r32-ded16",  8,  8, 32, 2, 1, 1, 1, 16),
        c("D64-g8-s8-r24-ded24",  8,  8, 24, 2, 1, 1, 1, 24),
        c("D64-g4-s8-r28-ded24",  4,  8, 28, 2, 1, 1, 1, 24),
        c("D64-g4-s8-r36-ded16",  4,  8, 36, 2, 1, 1, 1, 16),
        c("D64-g4-s8-r20-ded32",  4,  8, 20, 2, 1, 1, 1, 32),
        c("D64-g8-s16-r24-ded16", 8, 16, 24, 1, 1, 1, 1, 16),
        c("D64-g4-s16-r28-ded16", 4, 16, 28, 1, 1, 1, 1, 16),
        c("D64-g4-s16-r20-ded24", 4, 16, 20, 1, 1, 1, 1, 24),
        # 64-core Reuse candidates (16:16)
        c("R64-g8-s8-r48-reuse64",  8,  8, 48, 2, 1, 1, 0, 0),
        c("R64-g4-s16-r44-reuse64", 4, 16, 44, 1, 1, 1, 0, 0),
        # Policy & Chunk probes on D64 & R64
        c("D64-g8-s8-r24-ded24-v3-c1024", 8, 8, 24, 2, 1, 1, 1, 24, chunk=1024, visit=3),
        c("D64-g8-s8-r24-ded24-v4-c1024", 8, 8, 24, 2, 1, 1, 1, 24, chunk=1024, visit=4),
        c("D64-g8-s8-r24-ded24-v3-c512",  8, 8, 24, 2, 1, 1, 1, 24, chunk=512,  visit=3),
        c("D64-g8-s8-r24-ded24-v3-c2048", 8, 8, 24, 2, 1, 1, 1, 24, chunk=2048, visit=3),
        c("D64-g8-s8-r24-ded24-v3-c2048-sp2", 8, 8, 24, 2, 1, 1, 1, 24, chunk=2048, splits=2, visit=3),
        c("R64-g8-s8-r48-reuse64-v3-c1024", 8, 8, 48, 2, 1, 1, 0, 0, chunk=1024, visit=3),
        c("R64-g8-s8-r48-reuse64-v4-c1024", 8, 8, 48, 2, 1, 1, 0, 0, chunk=1024, visit=4),
        c("R64-g8-s8-r48-reuse64-v3-c2048", 8, 8, 48, 2, 1, 1, 0, 0, chunk=2048, visit=3),
        c("R64-g8-s8-r48-reuse64-v3-c4096", 8, 8, 48, 2, 1, 1, 0, 0, chunk=4096, visit=3),
        c("R64-g8-s8-r48-reuse64-v3-c8192", 8, 8, 48, 2, 1, 1, 0, 0, chunk=8192, visit=3),
    ]

    batch_16_8 = [
        c("P21-D64-g8-s8-r24-ded24-v0-c1024", 8, 8, 24, 1, 2, 1, 1, 24, chunk=1024, visit=0),
        c("P21-D64-g8-s8-r24-ded24-v3-c1024", 8, 8, 24, 1, 2, 1, 1, 24, chunk=1024, visit=3),
        c("P21-D64-g8-s8-r24-ded24-v3-c2048", 8, 8, 24, 1, 2, 1, 1, 24, chunk=2048, visit=3),
        c("P21-D64-g8-s8-r32-ded16-v3-c1024", 8, 8, 32, 1, 2, 1, 1, 16, chunk=1024, visit=3),
        c("P21-D64-g4-s4-r32-ded24-v3-c1024", 4, 4, 32, 2, 2, 1, 1, 24, chunk=1024, visit=3),
        c("P21-R64-g8-s8-r48-reuse64-v0-c1024", 8, 8, 48, 1, 2, 1, 0, 0, chunk=1024, visit=0),
        c("P21-R64-g8-s8-r48-reuse64-v3-c1024", 8, 8, 48, 1, 2, 1, 0, 0, chunk=1024, visit=3),
        c("P21-R64-g8-s8-r48-reuse64-v3-c2048", 8, 8, 48, 1, 2, 1, 0, 0, chunk=2048, visit=3),
    ]

    batch_24_8 = [
        c("P31-D64-g8-s8-r24-ded24-v3-c1024", 8, 8, 24, 1, 3, 1, 1, 24, chunk=1024, visit=3),
        c("P31-D64-g8-s8-r24-ded24-v3-c2048", 8, 8, 24, 1, 3, 1, 1, 24, chunk=2048, visit=3),
        c("P31-D64-g8-s8-r32-ded16-v3-c1024", 8, 8, 32, 1, 3, 1, 1, 16, chunk=1024, visit=3),
        c("P31-D64-g8-s4-r28-ded24-v3-c1024", 8, 4, 28, 2, 3, 1, 1, 24, chunk=1024, visit=3),
        c("P31-R64-g8-s8-r48-reuse64-v3-c1024", 8, 8, 48, 1, 3, 1, 0, 0, chunk=1024, visit=3),
        c("P31-R64-g8-s8-r48-reuse64-v3-c2048", 8, 8, 48, 1, 3, 1, 0, 0, chunk=2048, visit=3),
    ]
    return [("qp_16_16", 16, 16, batch_16_16), ("qp_16_8", 16, 8, batch_16_8), ("qp_24_8", 24, 8, batch_24_8)]


def run_batch(batch_name, qp_six, qp_two, cases, hostfile, rank0_ip, routes_path, custom_order_path, warmup=5, rounds=15, clock_align=1):
    bdir = RUN_DIR / batch_name
    bdir.mkdir(parents=True, exist_ok=True)
    iters = warmup + rounds
    worker_py = bdir / "worker.py"
    cfg_json = bdir / "batch_cfg.json"
    cfg_json.write_text(json.dumps({
        "cases": cases, "routes": str(routes_path), "custom_order": str(custom_order_path),
        "bdir": str(bdir), "binary": str(LOCAL_DIST / "bin" / "tilexr_combine_ht_test"),
        "lib64": str(LOCAL_DIST / "lib64"), "iters": iters, "comm_id": f"{rank0_ip}:29500",
        "domain": 209, "qp_six": qp_six, "qp_two": qp_two, "clock_align": clock_align,
    }), encoding="utf-8")

    worker_py.write_text(r"""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text())
rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
local_rank = int(os.environ["OMPI_COMM_WORLD_LOCAL_RANK"])
bdir = Path(cfg["bdir"])
rdir = bdir / f"rank-{rank}"
rdir.mkdir(parents=True, exist_ok=True)

lines = []
for cs in cfg["cases"]:
    cdir = bdir / cs["id"] / f"rank-{rank}"
    cdir.mkdir(parents=True, exist_ok=True)
    toks = [
        "--case-id", cs["id"],
        "--intra-cores", str(cs["intra"]),
        "--inter-cores", str(cs["inter"]),
        "--reducers", str(cs["reducers"]),
        "--peer-slots", str(cs["ps"]),
        "--port0-jetties", str(cs["p0"]),
        "--port1-jetties", str(cs["p1"]),
        "--batch-rounds", str(cs["br"]),
        "--wait", "0",
        "--visit-policy", str(cs["visit"]),
        "--rotate-start-by-chunk", "0",
        "--chunk", str(cs["chunk"]),
        "--splits", str(cs["splits"]),
        "--final-reduce-pipeline", str(cs["ded"]),
        "--final-blocks", str(cs["final"]),
        "--profile", str(cdir / "capture"),
    ]
    if cs["visit"] == 4:
        toks += ["--custom-order", cfg["custom_order"]]
    lines.append(" ".join(toks))

cases_file = rdir / "cases.txt"
cases_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

env = dict(os.environ)
ri_out = Path("/tmp/tilexr/admin/hccl_rootinfo_eid.json")
if not ri_out.is_file():
    if local_rank == 0:
        ri_out.parent.mkdir(parents=True, exist_ok=True)
        ri = json.loads(Path("/etc/hccl_rootinfo.json").read_text(encoding="utf-8"))
        for rk in ri.get("rank_list", []):
            for lv in rk.get("level_list", []):
                if "rank_addr_list" in lv:
                    lv["rank_addr_list"] = [a for a in lv["rank_addr_list"] if a.get("addr_type") == "EID"]
        tmp_ri = Path(f"/tmp/tilexr/admin/hccl_rootinfo_eid.{os.getpid()}.tmp")
        tmp_ri.write_text(json.dumps(ri), encoding="utf-8")
        tmp_ri.replace(ri_out)
    else:
        import time as _t
        for _ in range(100):
            if ri_out.is_file() and ri_out.stat().st_size > 100:
                break
            _t.sleep(0.05)
env["TILEXR_UDMA_ROOTINFO_PATH"] = str(ri_out)
env["LD_LIBRARY_PATH"] = cfg["lib64"] + ":" + env.get("LD_LIBRARY_PATH", "")
env["TILEXR_COMM_ID"] = cfg["comm_id"]
env["TILEXR_ENABLE_UDMA"] = "1"
env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(cfg["qp_six"] + cfg["qp_two"])
env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(cfg["qp_six"])

cmd = [
    cfg["binary"], "--mode", "pipeline", "--world", "64",
    "--rank", str(rank), "--device", str(local_rank), "--domain", str(cfg["domain"]),
    "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
    "--routes", cfg["routes"], "--iterations", str(cfg["iters"]),
    "--verify", "auto", "--timing-only", "1",
    "--batch-cases", str(cases_file),
]
if cfg["clock_align"]:
    cmd += ["--clock-align", "1"]

with (rdir / "stdout.log").open("wb") as fh:
    rc = subprocess.run(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
sys.exit(rc)
""", encoding="utf-8")

    last_rec = bdir / cases[-1]["id"] / "rank-63" / f"capture.rank63.round{iters - 1}.records"
    if not last_rec.is_file():
        mpi_cmd = (
            f"source /usr/local/Ascend/ascend-toolkit/set_env.sh && "
            f"/usr/local/openmpi/bin/mpirun --allow-run-as-root "
            f"--hostfile {hostfile} --map-by ppr:8:node --rank-by slot --bind-to none -np 64 "
            f"--mca oob_tcp_if_include 10.129.0.0/16 --mca btl_tcp_if_include 10.129.0.0/16 "
            f"--mca plm_rsh_args '-o StrictHostKeyChecking=no' "
            f"-x PATH -x LD_LIBRARY_PATH -x ASCEND_HOME_PATH -x ASCEND_OPP_PATH -x ASCEND_AICPU_PATH -x TOOLCHAIN_HOME "
            f"python3 {worker_py} {cfg_json}"
        )
        p = subprocess.run(["bash", "-c", mpi_cmd], capture_output=True, text=True, timeout=600)
        (bdir / "mpi.log").write_text(p.stdout + "\n---STDERR---\n" + p.stderr, encoding="utf-8")
        if p.returncode != 0:
            r0 = (bdir / "rank-0" / "stdout.log").read_text(errors="replace")[-1500:] if (bdir / "rank-0" / "stdout.log").exists() else ""
            return {"error": f"mpirun rc={p.returncode}", "mpi_tail": (p.stdout + p.stderr)[-1200:], "r0_tail": r0}

    for spath in (str(REPO / "tests" / "moonep_combine_ht"),
                  str(REPO / "tests" / "moonep_combine_ht" / "perf_suite" / "common")):
        if spath not in sys.path:
            sys.path.insert(0, spath)
    from profile_trace import timing_cycles

    parsed = {cs["id"]: {r: {} for r in range(64)} for cs in cases}
    for r in range(64):
        txt = (bdir / f"rank-{r}" / "stdout.log").read_text(errors="replace")
        for line in txt.splitlines():
            if not line.startswith("world=64 "):
                continue
            kv = {}
            for tok in line.split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
            cid = kv.get("case_id")
            if cid in parsed and kv.get("correctness") == "pass":
                rd = int(kv["round"])
                parsed[cid][r][rd] = float(kv["acl_us"])

    results = []
    for cs in cases:
        cid = cs["id"]
        acl_slowest = []
        cyc_slowest = []
        valid_rounds = 0
        for rd in range(warmup, iters):
            acls = [parsed[cid][r].get(rd) for r in range(64)]
            if any(x is None for x in acls):
                continue
            cycs = []
            ok = True
            for r in range(64):
                rec = bdir / cid / f"rank-{r}" / f"capture.rank{r}.round{rd}.records"
                if not rec.is_file():
                    ok = False
                    break
                cycs.append(timing_cycles(rec, r, cs["launch_blocks"]))
            if ok:
                acl_slowest.append(max(acls))
                cyc_slowest.append(max(cycs))
                valid_rounds += 1
        if not valid_rounds:
            results.append({"id": cid, "error": "no_valid_rounds"})
            continue
        med_acl = statistics.median(acl_slowest)
        med_cyc = statistics.median(cyc_slowest)
        ratio = med_cyc / med_acl if med_acl > 0 else 0.0
        if 20.0 <= ratio <= 80.0:
            cpu_mhz = 50.0
        elif 500.0 <= ratio <= 1500.0:
            cpu_mhz = 1000.0
        else:
            cpu_mhz = 50.0
        med_op_us = med_cyc / cpu_mhz
        bw_op_gbs = DATA_BYTES / (med_op_us * 1000.0)
        bw_acl_gbs = DATA_BYTES / (med_acl * 1000.0)
        results.append({
            "id": cid, "ded": cs["ded"], "launch_blocks": cs["launch_blocks"],
            "intra": cs["intra"], "inter": cs["inter"], "reducers": cs["reducers"],
            "final": cs["final"], "ps": cs["ps"], "p0": cs["p0"], "p1": cs["p1"],
            "chunk": cs["chunk"], "splits": cs["splits"], "visit": cs["visit"],
            "valid_rounds": valid_rounds,
            "med_op_us": round(med_op_us, 2),
            "min_op_us": round(min(cyc_slowest) / cpu_mhz, 2),
            "med_acl_us": round(med_acl, 2),
            "bw_op_GBs": round(bw_op_gbs, 2),
            "bw_acl_GBs": round(bw_acl_gbs, 2),
            "cycles_per_us_inferred": cpu_mhz,
            "raw_cyc_acl_ratio": round(ratio, 2),
        })
    return results


def run_detailed_profile(tag_name, cs, hostfile, rank0_ip, routes_path, custom_order_path, cycles_per_us, clock_align=1):
    pdir = RUN_DIR / f"profile_{tag_name}"
    pdir.mkdir(parents=True, exist_ok=True)
    worker_py = pdir / "prof_worker.py"
    cfg = {
        "cs": cs, "routes": str(routes_path), "custom_order": str(custom_order_path),
        "pdir": str(pdir), "binary": str(LOCAL_DIST / "bin" / "tilexr_combine_ht_test"),
        "lib64": str(LOCAL_DIST / "lib64"), "comm_id": f"{rank0_ip}:29500",
        "domain": 209, "clock_align": clock_align,
    }
    cfg_json = pdir / "cfg.json"
    cfg_json.write_text(json.dumps(cfg), encoding="utf-8")
    worker_py.write_text(r"""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text())
cs = cfg["cs"]
rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
local_rank = int(os.environ["OMPI_COMM_WORLD_LOCAL_RANK"])
rdir = Path(cfg["pdir"]) / f"rank-{rank}"
rdir.mkdir(parents=True, exist_ok=True)
env = dict(os.environ)
ri_out = Path("/tmp/tilexr/admin/hccl_rootinfo_eid.json")
if not ri_out.is_file():
    if local_rank == 0:
        ri_out.parent.mkdir(parents=True, exist_ok=True)
        ri = json.loads(Path("/etc/hccl_rootinfo.json").read_text(encoding="utf-8"))
        for rk in ri.get("rank_list", []):
            for lv in rk.get("level_list", []):
                if "rank_addr_list" in lv:
                    lv["rank_addr_list"] = [a for a in lv["rank_addr_list"] if a.get("addr_type") == "EID"]
        tmp_ri = Path(f"/tmp/tilexr/admin/hccl_rootinfo_eid.{os.getpid()}.tmp")
        tmp_ri.write_text(json.dumps(ri), encoding="utf-8")
        tmp_ri.replace(ri_out)
    else:
        import time as _t
        for _ in range(100):
            if ri_out.is_file() and ri_out.stat().st_size > 100:
                break
            _t.sleep(0.05)
env["TILEXR_UDMA_ROOTINFO_PATH"] = str(ri_out)
env["LD_LIBRARY_PATH"] = cfg["lib64"] + ":" + env.get("LD_LIBRARY_PATH", "")
env["TILEXR_COMM_ID"] = cfg["comm_id"]
env["TILEXR_ENABLE_UDMA"] = "1"
env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(cs["qp_six"] + cs["qp_two"])
env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(cs["qp_six"])
cmd = [
    cfg["binary"], "--mode", "pipeline", "--world", "64",
    "--rank", str(rank), "--device", str(local_rank), "--domain", str(cfg["domain"]),
    "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
    "--routes", cfg["routes"], "--iterations", "4", "--detailed-round", "3",
    "--verify", "auto",
    "--intra-cores", str(cs["intra"]), "--inter-cores", str(cs["inter"]),
    "--reducers", str(cs["reducers"]), "--peer-slots", str(cs["ps"]),
    "--port0-jetties", str(cs["p0"]), "--port1-jetties", str(cs["p1"]),
    "--batch-rounds", str(cs["br"]), "--wait", "0",
    "--visit-policy", str(cs["visit"]), "--rotate-start-by-chunk", "0",
    "--chunk", str(cs["chunk"]), "--splits", str(cs["splits"]),
    "--final-reduce-pipeline", str(cs["ded"]), "--final-blocks", str(cs["final"]),
    "--profile", str(rdir / "capture"),
]
if cs["visit"] == 4:
    cmd += ["--custom-order", cfg["custom_order"]]
if cfg["clock_align"]:
    cmd += ["--clock-align", "1"]
with (rdir / "stdout.log").open("wb") as fh:
    rc = subprocess.run(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
sys.exit(rc)
""", encoding="utf-8")
    mpi_cmd = (
        f"source /usr/local/Ascend/ascend-toolkit/set_env.sh && "
        f"/usr/local/openmpi/bin/mpirun --allow-run-as-root "
        f"--hostfile {hostfile} --map-by ppr:8:node --rank-by slot --bind-to none -np 64 "
        f"--mca oob_tcp_if_include 10.129.0.0/16 --mca btl_tcp_if_include 10.129.0.0/16 "
        f"--mca plm_rsh_args '-o StrictHostKeyChecking=no' "
        f"-x PATH -x LD_LIBRARY_PATH -x ASCEND_HOME_PATH -x ASCEND_OPP_PATH -x ASCEND_AICPU_PATH -x TOOLCHAIN_HOME "
        f"python3 {worker_py} {cfg_json}"
    )
    p = subprocess.run(["bash", "-c", mpi_cmd], capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        return {"error": f"profile mpirun rc={p.returncode}", "tail": (p.stdout + p.stderr)[-800:]}
    for spath in (str(REPO / "tests" / "moonep_combine_ht"),
                  str(REPO / "tests" / "moonep_combine_ht" / "perf_suite" / "common")):
        if spath not in sys.path:
            sys.path.insert(0, spath)
    from profile_trace import export_profile
    export_profile(pdir, cs["id"], cycles_per_us, "pipeline", 64, 3)
    pm = pdir / "phase_metrics.json"
    if pm.is_file():
        return json.loads(pm.read_text())
    return {"error": "phase_metrics.json missing"}


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    report = {"tag": TAG, "commit": COMMIT}

    report["dist_ok"] = build_and_distribute()

    routes_path = RUN_DIR / "routes_ep64.u8"
    if not routes_path.is_file():
        if REF_ROUTES.is_file() and REF_ROUTES.stat().st_size == 64 * 8192 * 6:
            routes_path.write_bytes(REF_ROUTES.read_bytes())
        else:
            sys.path.insert(0, str(REPO / "tests" / "moonep_combine_ht"))
            from perf_suite.common.benchmark import generate_routes
            generate_routes(routes_path, 64, 8192, 6, 256)
    custom_order_path = RUN_DIR / "custom_order_local_first.u8"
    custom_order_path.write_bytes(make_custom_order_local_first(64))

    sp_name, workers, rank0_ip, pre_status = wait_for_runnable_superpod()
    report["selected_superpod"] = sp_name
    report["workers"] = workers
    report["pre_status"] = pre_status

    hostfile = RUN_DIR / "hostfile"
    hostfile.write_text("\n".join(f"{w} slots=8" for w in workers) + "\n", encoding="utf-8")

    try:
        kill_train_on_workers(workers)
        for _ in range(12):
            st = check_superpod(workers)
            if all(v == "IDLE" for v in st.values()):
                break
            time.sleep(2)
        report["post_kill_status"] = st
        if not all(v == "IDLE" for v in st.values()):
            raise RuntimeError(f"Workers not fully idle after killing train.py: {st}")

        all_results = []
        batches = build_case_batches()
        clock_align = 1
        for bname, qs, qt, cases in batches:
            res = run_batch(bname, qs, qt, cases, hostfile, rank0_ip, routes_path, custom_order_path,
                            warmup=5, rounds=15, clock_align=clock_align)
            if isinstance(res, dict) and "error" in res:
                report[f"{bname}_error"] = res
            else:
                all_results.extend(res)

        report["clock_align_used"] = clock_align
        report["results"] = sorted(
            [r for r in all_results if "med_op_us" in r],
            key=lambda x: x["med_op_us"]
        )
        report["errors"] = [r for r in all_results if "error" in r]

        all_cases_map = {cs["id"]: cs for _, _, _, clist in batches for cs in clist}
        ded64 = [r for r in report["results"] if r["ded"] == 1 and r["launch_blocks"] == 64]
        reuse64 = [r for r in report["results"] if r["ded"] == 0 and r["launch_blocks"] == 64]
        profiles = {}
        if ded64:
            best_d = ded64[0]
            profiles["best_ded64"] = {
                "case": best_d["id"],
                "metrics": run_detailed_profile(
                    "best_ded64", all_cases_map[best_d["id"]], hostfile, rank0_ip,
                    routes_path, custom_order_path, best_d["cycles_per_us_inferred"], clock_align
                ),
            }
        if reuse64:
            best_r = reuse64[0]
            profiles["best_reuse64"] = {
                "case": best_r["id"],
                "metrics": run_detailed_profile(
                    "best_reuse64", all_cases_map[best_r["id"]], hostfile, rank0_ip,
                    routes_path, custom_order_path, best_r["cycles_per_us_inferred"], clock_align
                ),
            }
        report["profiles"] = profiles
    finally:
        report["train_restored"] = restore_train_on_workers(workers)

    (RUN_DIR / "sweep_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    compact = {
        "tag": report["tag"],
        "selected_superpod": report.get("selected_superpod"),
        "workers": report.get("workers"),
        "clock_align_used": report.get("clock_align_used"),
        "train_restored": report.get("train_restored"),
        "batch_errors": {k: v for k, v in report.items() if k.endswith("_error")},
        "errors": report.get("errors"),
        "results": report.get("results"),
        "profiles": {},
    }
    for k, v in report.get("profiles", {}).items():
        m = v.get("metrics", {})
        if isinstance(m, dict):
            compact["profiles"][k] = {
                "case": v["case"],
                "summary": {mk: mv for mk, mv in m.items() if mk not in ("ranks", "per_rank", "events", "submissions")},
            }
        else:
            compact["profiles"][k] = v
    print("REPORT_JSON_BEGIN")
    print(json.dumps(compact, ensure_ascii=False))
    print("REPORT_JSON_END")


if __name__ == "__main__":
    main()
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", default=None)
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    parser.add_argument("--commit", default=DEFAULT_COMMIT)
    parser.add_argument("--tag", default="t9_base")
    parser.add_argument("--max-wait", type=int, default=1800)
    args, _ = parser.parse_known_args()
    if args.args_file and Path(args.args_file).is_file():
        cfg = json.loads(Path(args.args_file).read_text(encoding="utf-8"))
        if isinstance(cfg, dict):
            for k in ("branch", "commit", "tag", "max_wait"):
                if k in cfg and cfg[k] is not None:
                    setattr(args, k, cfg[k])

    remote_repo = f"/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_{args.tag}"
    install_shared = f"/mnt/sfsturbo/tilexr/workspaces/admin/installs/{args.tag}"
    local_dist = f"/tmp/tilexr/admin/{args.tag}"
    run_dir = f"/mnt/sfsturbo/tilexr/workspaces/admin/runs/{args.tag}"

    sync_info = sync_repo_to_remote(args.branch, args.commit, remote_repo)

    remote_runner = f"{run_dir}/run_ep64_sweep.py"
    upload_cmd = f"mkdir -p {run_dir} && cat > {remote_runner} && chmod +x {remote_runner} && echo SCRIPT_OK"
    p = subprocess.run(
        ssh_cmd() + [upload_cmd],
        input=REMOTE_CLUSTER_RUNNER.replace("\r\n", "\n").encode("utf-8"),
        capture_output=True, timeout=60,
    )
    if p.returncode != 0:
        raise RuntimeError(f"failed to write remote runner: {p.stderr.decode('utf-8', errors='replace')[-500:]}")

    run_cmd = (
        f"python3 {remote_runner} {remote_repo} {install_shared} {local_dist} "
        f"{run_dir} {args.tag} {sync_info['commit']} {args.max_wait}\n"
    )
    rc, out, err = run_remote_bash(run_cmd, timeout=2400)
    m = re.search(r"REPORT_JSON_BEGIN\s*(\{.*\})\s*REPORT_JSON_END", out, re.S)
    result = {
        "sync": sync_info,
        "rc": rc,
        "report": json.loads(m.group(1)) if m else None,
        "stdout_tail": out[-3000:] if not m else "",
        "stderr_tail": err[-1500:] if rc != 0 else "",
    }
    if rc != 0:
        sys.stderr.write(clean(f"remote rc={rc}\nSTDOUT_TAIL:\n{out[-1200:]}\nSTDERR_TAIL:\n{err[-1200:]}\n")[-2800:])
        sys.exit(rc)
    print(clean(json.dumps(result, ensure_ascii=False, indent=2))[:60000])


if __name__ == "__main__":
    main()
