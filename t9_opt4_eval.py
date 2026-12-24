#!/usr/bin/env python3
"""Sync TileXR base to new ModelArts job (08e534e0-0b5b-4112-a70a-ceed43014e2c, port 30343),
apply t9_opt4.patch, build+host-verify+distribute across all 16 Pod-network workers (port 2222),
run 18-case Opt4 matrix (Dedicated vr=4/8/16 + Reuse SyncAll + Reuse ReducerOverlap) on 32p+32p
with --clock-align 1, verify all 3 winners with --verify all, and restore train.py in finally."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

KEY = r"C:\Users\z00813871\.ssh\public_huabei3_fp8.pem"
ENTRY_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "30343"
REPO_URL = "https://github.com/LingquLab/TileXR.git"
DEFAULT_BRANCH = "bench/t7-ep64-clock-9e2917e9"
DEFAULT_COMMIT = "074f32cdf932b336bfe7b3f47dc0f771d5d63f90"
BASE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_t9_base"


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


def upload_bytes(data: bytes, remote_path: str, timeout: int = 120):
    cmd = f"mkdir -p $(dirname '{remote_path}') && cat > '{remote_path}' && echo UPLOAD_OK"
    p = subprocess.run(ssh_cmd() + [cmd], input=data, capture_output=True, timeout=timeout)
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    err = clean(p.stderr.decode("utf-8", errors="replace"))
    if p.returncode != 0 or "UPLOAD_OK" not in out:
        raise RuntimeError(f"upload to {remote_path} failed rc={p.returncode}: {err[-500:]}")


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
        f"mkdir -p $(dirname {remote_repo}) && rm -rf {stage} && mkdir -p {stage} && tar -xzf - -C {stage} "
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
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

BASE_REPO = Path(sys.argv[1])
OPT_REPO = Path(sys.argv[2])
PATCH_FILE = Path(sys.argv[3])
INSTALL_SHARED = Path(sys.argv[4])
LOCAL_DIST = Path(sys.argv[5])
RUN_DIR = Path(sys.argv[6])
TAG = sys.argv[7]
BUILD_ID = sys.argv[8]
MAX_WAIT = int(sys.argv[9])

JOB_PREFIX = "ma-job-08e534e0-0b5b-4112-a70a-ceed43014e2c"
WORKER_HOSTS = {
    f"w{i}": f"{JOB_PREFIX}-worker-{i}.{JOB_PREFIX}" for i in range(16)
}
SP_A_PREF = ["w4", "w5", "w6", "w7", "w3", "w2", "w1", "w0"]
SP_B_PREF = ["w12", "w13", "w14", "w15", "w11", "w10", "w9", "w8"]

SSH_BASE = [
    "ssh", "-T", "-p", "2222", "-i", "/root/.ssh/id_rsa",
    "-o", "ControlMaster=no", "-o", "ControlPath=none",
    "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=8",
]
MPI_RSH = "-p 2222 -i /root/.ssh/id_rsa -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
MPI_NET = "12.16.0.0/16"

TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_PY = f"{TRAIN_DIR}/train.py"
TRAIN_PYTHON = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"

DATA_BYTES = 8192 * 6 * 7168 * 2  # 704,643,072 bytes


def check_worker_status(w):
    host = WORKER_HOSTS[w]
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
        p = subprocess.run(SSH_BASE + [f"root@{host}", "bash -s"], input=script,
                           capture_output=True, text=True, timeout=20)
        lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        return lines[-1] if lines else f"SSH_ERR_{p.returncode}"
    except subprocess.TimeoutExpired:
        return "SSH_TIMEOUT"


def resolve_worker_ip(w):
    host = WORKER_HOSTS[w]
    p = subprocess.run(
        SSH_BASE + [f"root@{host}", 'hostname -I | tr " " "\\n" | grep "^12\\." | head -n 1'],
        capture_output=True, text=True, timeout=15,
    )
    lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip().startswith("12.")]
    if not lines:
        raise RuntimeError(f"failed to resolve 12.x IP for {w} ({host}): {p.stdout[-200:]}")
    return lines[-1]


def check_superpod(workers):
    with ThreadPoolExecutor(max_workers=len(workers)) as ex:
        res = list(ex.map(check_worker_status, workers))
    return dict(zip(workers, res))


def kill_train_on_workers(workers):
    script = "pkill -f 'synthetic-training-20261221T022447Z/train.py' || true; sleep 1; pkill -9 -f 'synthetic-training-20261221T022447Z/train.py' || true\n"
    def _one(w):
        subprocess.run(SSH_BASE + [f"root@{WORKER_HOSTS[w]}", "bash -s"], input=script,
                       capture_output=True, text=True, timeout=30)
    with ThreadPoolExecutor(max_workers=len(workers)) as ex:
        list(ex.map(_one, workers))


def restore_train_on_workers(workers):
    script = f"""
if [ -f "{TRAIN_PY}" ]; then
  pkill -f 'synthetic-training-20261221T022447Z/train.py' || true
  sleep 1
  mkdir -p "{TRAIN_DIR}/logs"
  for r in 0 1 2 3 4 5 6 7; do
    nohup {TRAIN_PYTHON} {TRAIN_PY} --rank $r --device $r --duration 3600 --out-dir {TRAIN_DIR} > {TRAIN_DIR}/logs/rank_${{r}}.log 2>&1 < /dev/null &
  done
  sleep 2
  ps -ef | grep -c 'synthetic-training-20261221T022447Z/train.py' || true
else
  echo "NO_TRAIN_PY"
fi
"""
    def _one(w):
        p = subprocess.run(SSH_BASE + [f"root@{WORKER_HOSTS[w]}", "bash -s"], input=script,
                           capture_output=True, text=True, timeout=30)
        lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        return lines[-1] if lines else "ERR"
    with ThreadPoolExecutor(max_workers=len(workers)) as ex:
        return dict(zip(workers, ex.map(_one, workers)))


def make_custom_order_spread(world: int = 64) -> bytes:
    assert world == 64
    out = bytearray()
    for src in range(64):
        s, l, sp = src // 8, src % 8, (src // 8) // 4
        same = [((s % 4) + d) % 4 + sp * 4 for d in (1, 2, 3)]
        cross = [((s % 4) + k) % 4 + (1 - sp) * 4 for k in range(4)]
        remote_servers = [cross[0], same[0], cross[1], same[1], cross[2], same[2], cross[3]]
        peers = []
        for j in range(8):
            for d in range(7):
                idx = (d + j) % 7
                ds = remote_servers[idx]
                loc = (l + j + idx) % 8
                peers.append(ds * 8 + loc)
        assert len(peers) == 56 and len(set(peers)) == 56
        out.extend(peers)
    return bytes(out)


def apply_patch_build_and_distribute():
    bin_shared = INSTALL_SHARED / "bin" / "tilexr_combine_ht_test"
    diag_kernel = INSTALL_SHARED / "lib64" / "tilexr" / "kernels" / "tilexr_diagnostics_op.o"
    stamp = INSTALL_SHARED / ".built_id"
    if not (bin_shared.is_file() and diag_kernel.is_file() and stamp.is_file() and stamp.read_text().strip() == BUILD_ID):
        build_dir = Path(f"/tmp/tilexr/admin/build_{TAG}")
        stage_install = Path(f"{INSTALL_SHARED}_stage")
        cmd = f"""
set -euo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
rm -rf "{OPT_REPO}_stage"
cp -a "{BASE_REPO}" "{OPT_REPO}_stage"
cd "{OPT_REPO}_stage"
python3 -c "import pathlib, re; txt=pathlib.Path('{PATCH_FILE}').read_text(encoding='utf-8'); files=re.findall(r'^\\+\\+\\+ b/(.+)$', txt, re.M); [pathlib.Path(f).write_bytes(pathlib.Path(f).read_bytes().replace(b'\\r\\n', b'\\n')) for f in files if pathlib.Path(f).is_file()]"
patch -p1 --batch --forward < "{PATCH_FILE}"
rm -rf "{OPT_REPO}_old"
[ ! -d "{OPT_REPO}" ] || mv "{OPT_REPO}" "{OPT_REPO}_old"
mv "{OPT_REPO}_stage" "{OPT_REPO}"
rm -rf "{OPT_REPO}_old"
mkdir -p "{build_dir}"
cmake -S "{OPT_REPO}" -B "{build_dir}" \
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
if cmake --build "{build_dir}" --target test_tilexr_combine_ht_pipeline_contract -j 16 2>/dev/null; then
  LD_LIBRARY_PATH="{build_dir}/src/ep/combine_ht:{build_dir}/src/comm:${{LD_LIBRARY_PATH:-}}" \
    "$(find "{build_dir}" -name test_tilexr_combine_ht_pipeline_contract -type f | head -n 1)"
fi
rm -rf "{stage_install}"
mkdir -p "{stage_install}/bin" "{stage_install}/lib64/tilexr/kernels"
cp -f "{build_dir}/src/moonep/combine_ht/tilexr_combine_ht_test" "{stage_install}/bin/tilexr_combine_ht_test"
cp -f "{build_dir}/src/moonep/combine_ht/tilexr_combine_ht_acl.json" "{stage_install}/bin/tilexr_combine_ht_acl.json"
find "{build_dir}/src" -maxdepth 4 -name "libtile*.so*" -exec cp -af -t "{stage_install}/lib64/" {{}} +
find "{build_dir}/src" -path "*/tilexr/kernels/*.o" -exec cp -af -t "{stage_install}/lib64/tilexr/kernels/" {{}} +
echo "{BUILD_ID}" > "{stage_install}/.built_id"
rm -rf "{INSTALL_SHARED}_old"
[ ! -d "{INSTALL_SHARED}" ] || mv "{INSTALL_SHARED}" "{INSTALL_SHARED}_old"
mv "{stage_install}" "{INSTALL_SHARED}"
rm -rf "{INSTALL_SHARED}_old"
LD_LIBRARY_PATH="{INSTALL_SHARED}/lib64:${{LD_LIBRARY_PATH:-}}" "{INSTALL_SHARED}/bin/tilexr_combine_ht_test" --mode host
"""
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            raise RuntimeError(f"build failed rc={p.returncode}\nSTDOUT:\n{p.stdout[-2500:]}\nSTDERR:\n{p.stderr[-2500:]}")

    def _dist(w):
        host = WORKER_HOSTS[w]
        dcmd = (
            f"ls {INSTALL_SHARED}/bin >/dev/null 2>&1; "
            f"mkdir -p {LOCAL_DIST.parent} && rm -rf {LOCAL_DIST}_stage && "
            f"cp -a {INSTALL_SHARED} {LOCAL_DIST}_stage && "
            f"rm -rf {LOCAL_DIST}_old && "
            f"( [ ! -d {LOCAL_DIST} ] || mv {LOCAL_DIST} {LOCAL_DIST}_old ) && "
            f"mv {LOCAL_DIST}_stage {LOCAL_DIST} && rm -rf {LOCAL_DIST}_old && echo DIST_OK"
        )
        try:
            p = subprocess.run(SSH_BASE + [f"root@{host}", dcmd], capture_output=True, text=True, timeout=60)
            return p.returncode == 0 and "DIST_OK" in p.stdout
        except subprocess.TimeoutExpired:
            return False
    all_w = [f"w{i}" for i in range(16)]
    with ThreadPoolExecutor(max_workers=16) as ex:
        ok = dict(zip(all_w, ex.map(_dist, all_w)))
    return ok


def wait_for_runnable_superpod():
    t0 = time.monotonic()
    last_states = {}
    all_workers = [f"w{i}" for i in range(16)]
    while time.monotonic() - t0 < MAX_WAIT:
        st = check_superpod(all_workers)
        last_states = st
        a_ok = [w for w in SP_A_PREF if st.get(w) == "IDLE" or str(st.get(w, "")).startswith("ONLY_TRAIN")]
        b_ok = [w for w in SP_B_PREF if st.get(w) == "IDLE" or str(st.get(w, "")).startswith("ONLY_TRAIN")]
        if len(a_ok) >= 4 and len(b_ok) >= 4:
            chosen_a = sorted(a_ok[:4], key=lambda x: int(x[1:]))
            chosen_b = sorted(b_ok[:4], key=lambda x: int(x[1:]))
            chosen = chosen_a + chosen_b
            ips = [resolve_worker_ip(w) for w in chosen]
            return "cross_sp_32_32", chosen, ips, {w: st[w] for w in chosen}
        time.sleep(5)
    raise TimeoutError(f"Need 4 runnable in spA + 4 in spB within {MAX_WAIT}s: {last_states}")


def build_cases():
    def c(cid, intra, inter, reducers, ps, p0, p1, ded, final, chunk=1024, splits=1, visit=4, ri=0, vr=0, ovlp=0):
        producers = intra + inter + reducers
        launch = producers + ded * final
        assert producers <= 64 and launch <= 64 and reducers <= 48, cid
        units = inter * ps
        return {
            "id": cid, "intra": intra, "inter": inter, "reducers": reducers,
            "ps": ps, "p0": p0, "p1": p1, "ded": ded, "final": final,
            "chunk": chunk, "splits": splits, "visit": visit, "ri": ri, "vr": vr, "ovlp": ovlp,
            "launch_blocks": launch, "qp_six": units * p0, "qp_two": units * p1,
        }

    return [
        # 1. Dedicated 64-core (Opt4 engine + vr=4/8/16 peak push)
        c("D64-g8-s16-r16-ded24-v4spr-sp1-vr4",  8, 16, 16, 1, 3, 1, 1, 24, chunk=1024, splits=1, visit=4, ri=0, vr=4,  ovlp=0),
        c("D64-g8-s16-r16-ded24-v4spr-sp1-vr8",  8, 16, 16, 1, 3, 1, 1, 24, chunk=1024, splits=1, visit=4, ri=0, vr=8,  ovlp=0),
        c("D64-g8-s16-r16-ded24-v4spr-sp1-vr16", 8, 16, 16, 1, 3, 1, 1, 24, chunk=1024, splits=1, visit=4, ri=0, vr=16, ovlp=0),
        c("D64-g4-s14-r24-ded22-v4spr-sp1-vr4",  4, 14, 24, 1, 3, 1, 1, 22, chunk=1024, splits=1, visit=4, ri=0, vr=4,  ovlp=0),
        c("D64-g4-s14-r24-ded22-v4spr-sp1-vr8",  4, 14, 24, 1, 3, 1, 1, 22, chunk=1024, splits=1, visit=4, ri=0, vr=8,  ovlp=0),
        c("D64-g8-s14-r18-ded24-v4spr-sp1-vr8",  8, 14, 18, 1, 3, 1, 1, 24, chunk=1024, splits=1, visit=4, ri=0, vr=8,  ovlp=0),
        # 2. Reuse 64-core Scheme A: Strict SyncAll (ovlp=0) + Opt4 3/4-row FinalReduce & InterSend
        c("R64-sync-g4-s16-r44-c1024-sp1-ri0-vr0", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=0, vr=0, ovlp=0),
        c("R64-sync-g4-s16-r44-c1024-sp1-ri1-vr8", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=0),
        c("R64-sync-g4-s16-r44-c1024-sp1-ri1-vr4", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=4, ovlp=0),
        c("R64-sync-g4-s16-r44-c1024-sp4-ri1-vr8", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=4, visit=4, ri=1, vr=8, ovlp=0),
        c("R64-sync-g8-s16-r40-c1024-sp1-ri1-vr8", 8, 16, 40, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=0),
        c("R64-sync-g4-s14-r46-c1024-sp1-ri1-vr8", 4, 14, 46, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=0),
        # 3. Reuse 64-core Scheme B: Dynamic Reducer-Overlap (ovlp=1, NO SyncAll, 0 dedicated FinalReduce cores)
        c("R64-ovlp-g8-s16-r40-c1024-sp1-ri1-vr8", 8, 16, 40, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=1),
        c("R64-ovlp-g8-s16-r40-c1024-sp1-ri1-vr4", 8, 16, 40, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=4, ovlp=1),
        c("R64-ovlp-g4-s16-r44-c1024-sp1-ri1-vr8", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=1),
        c("R64-ovlp-g4-s16-r44-c1024-sp1-ri1-vr4", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=4, ovlp=1),
        c("R64-ovlp-g4-s14-r46-c1024-sp1-ri1-vr8", 4, 14, 46, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=1, vr=8, ovlp=1),
        c("R64-ovlp-g4-s16-r44-c1024-sp1-ri0-vr0", 4, 16, 44, 1, 3, 1, 0, 0, chunk=1024, splits=1, visit=4, ri=0, vr=0, ovlp=1),
    ]


def run_batch(cases, hostfile, rank0_ip, routes_path, spread_path, warmup=5, rounds=15, clock_align=1):
    bdir = RUN_DIR / "qp_48_16"
    bdir.mkdir(parents=True, exist_ok=True)
    iters = warmup + rounds
    worker_py = bdir / "worker.py"
    cfg_json = bdir / "batch_cfg.json"
    cfg_json.write_text(json.dumps({
        "cases": cases, "routes": str(routes_path), "spread": str(spread_path),
        "bdir": str(bdir), "binary": str(LOCAL_DIST / "bin" / "tilexr_combine_ht_test"),
        "lib64": str(LOCAL_DIST / "lib64"), "iters": iters, "comm_id": f"{rank0_ip}:29500",
        "domain": 209, "qp_six": 48, "qp_two": 16, "clock_align": clock_align,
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
        "--batch-rounds", "1",
        "--wait", "0",
        "--visit-policy", str(cs["visit"]),
        "--rotate-start-by-chunk", "0",
        "--reuse-interleave", str(cs["ri"]),
        "--inter-visit-rows", str(cs["vr"]),
        "--reuse-reducer-overlap", str(cs["ovlp"]),
        "--chunk", str(cs["chunk"]),
        "--splits", str(cs["splits"]),
        "--final-reduce-pipeline", str(cs["ded"]),
        "--final-blocks", str(cs["final"]),
        "--profile", str(cdir / "capture"),
    ]
    if cs["visit"] == 4:
        toks += ["--custom-order", cfg["spread"]]
    lines.append(" ".join(toks))

cases_file = rdir / "cases.txt"
cases_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

env = dict(os.environ)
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

    for attempt in range(2):
        for cs in cases:
            croot = bdir / cs["id"]
            if croot.exists():
                subprocess.run(["rm", "-rf", str(croot)], check=False)
        mpi_cmd = (
            f"source /usr/local/Ascend/ascend-toolkit/set_env.sh && "
            f"/usr/local/openmpi/bin/mpirun --allow-run-as-root "
            f"--hostfile {hostfile} --map-by ppr:8:node --rank-by slot --bind-to none -np 64 "
            f"--mca oob_tcp_if_include {MPI_NET} --mca btl_tcp_if_include {MPI_NET} --mca routed direct "
            f"--mca plm_rsh_args '{MPI_RSH}' "
            f"-x PATH -x LD_LIBRARY_PATH -x ASCEND_HOME_PATH -x ASCEND_OPP_PATH -x ASCEND_AICPU_PATH -x TOOLCHAIN_HOME "
            f"python3 {worker_py} {cfg_json}"
        )
        p = subprocess.run(["bash", "-c", mpi_cmd], capture_output=True, text=True, timeout=600)
        (bdir / f"mpi_try{attempt}.log").write_text(p.stdout + "\n---STDERR---\n" + p.stderr, encoding="utf-8")
        if p.returncode == 0:
            break
        r0 = (bdir / "rank-0" / "stdout.log").read_text(errors="replace")[-1200:] if (bdir / "rank-0" / "stdout.log").exists() else ""
        if attempt == 0 and ("clock deadline allgather" in r0 or "SleepAt" in r0):
            time.sleep(3)
            continue
        return {"error": f"mpirun rc={p.returncode}", "mpi_tail": (p.stdout + p.stderr)[-900:], "r0_tail": r0}

    for spath in (str(OPT_REPO / "tests" / "moonep_combine_ht"),
                  str(OPT_REPO / "tests" / "moonep_combine_ht" / "perf_suite" / "common")):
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
                parsed[cid][r][int(kv["round"])] = float(kv["acl_us"])

    results = []
    for cs in cases:
        cid = cs["id"]
        acl_slowest, cyc_slowest = [], []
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
        if not acl_slowest:
            results.append({"id": cid, "error": "no_valid_rounds"})
            continue
        med_acl = statistics.median(acl_slowest)
        med_cyc = statistics.median(cyc_slowest)
        ratio = med_cyc / med_acl if med_acl > 0 else 0.0
        cpu_mhz = 1000.0 if 500.0 <= ratio <= 1500.0 else 50.0
        med_op_us = med_cyc / cpu_mhz
        results.append({
            "id": cid, "ded": cs["ded"], "ovlp": cs["ovlp"], "intra": cs["intra"], "inter": cs["inter"],
            "reducers": cs["reducers"], "final": cs["final"], "chunk": cs["chunk"],
            "splits": cs["splits"], "visit": cs["visit"], "ri": cs["ri"], "vr": cs["vr"],
            "valid_rounds": len(acl_slowest),
            "med_op_us": round(med_op_us, 2),
            "min_op_us": round(min(cyc_slowest) / cpu_mhz, 2),
            "med_acl_us": round(med_acl, 2),
            "bw_op_GBs": round(DATA_BYTES / (med_op_us * 1000.0), 2),
            "bw_acl_GBs": round(DATA_BYTES / (med_acl * 1000.0), 2),
        })
    return results


def run_verify_all(tag_name, cs, hostfile, rank0_ip, routes_path, spread_path, clock_align=1):
    vdir = RUN_DIR / f"verify_{tag_name}"
    if vdir.exists():
        subprocess.run(["rm", "-rf", str(vdir)], check=False)
    vdir.mkdir(parents=True, exist_ok=True)
    worker_py = vdir / "ver_worker.py"
    cfg_json = vdir / "cfg.json"
    cfg_json.write_text(json.dumps({
        "cs": cs, "routes": str(routes_path), "spread": str(spread_path),
        "vdir": str(vdir), "binary": str(LOCAL_DIST / "bin" / "tilexr_combine_ht_test"),
        "lib64": str(LOCAL_DIST / "lib64"), "comm_id": f"{rank0_ip}:29500",
        "domain": 209, "clock_align": clock_align,
    }), encoding="utf-8")
    worker_py.write_text(r"""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text())
cs = cfg["cs"]
rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
local_rank = int(os.environ["OMPI_COMM_WORLD_LOCAL_RANK"])
rdir = Path(cfg["vdir"]) / f"rank-{rank}"
rdir.mkdir(parents=True, exist_ok=True)
env = dict(os.environ)
env["LD_LIBRARY_PATH"] = cfg["lib64"] + ":" + env.get("LD_LIBRARY_PATH", "")
env["TILEXR_COMM_ID"] = cfg["comm_id"]
env["TILEXR_ENABLE_UDMA"] = "1"
env["TILEXR_UDMA_SHARED_QP_COUNT"] = "64"
env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = "48"
cmd = [
    cfg["binary"], "--mode", "pipeline", "--world", "64",
    "--rank", str(rank), "--device", str(local_rank), "--domain", str(cfg["domain"]),
    "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
    "--routes", cfg["routes"], "--iterations", "2", "--verify", "all", "--timing-only", "1",
    "--intra-cores", str(cs["intra"]), "--inter-cores", str(cs["inter"]),
    "--reducers", str(cs["reducers"]), "--peer-slots", str(cs["ps"]),
    "--port0-jetties", str(cs["p0"]), "--port1-jetties", str(cs["p1"]),
    "--batch-rounds", "1", "--wait", "0",
    "--visit-policy", str(cs["visit"]), "--rotate-start-by-chunk", "0",
    "--reuse-interleave", str(cs["ri"]), "--inter-visit-rows", str(cs["vr"]),
    "--reuse-reducer-overlap", str(cs["ovlp"]),
    "--chunk", str(cs["chunk"]), "--splits", str(cs["splits"]),
    "--final-reduce-pipeline", str(cs["ded"]), "--final-blocks", str(cs["final"]),
    "--profile", str(rdir / "capture"),
]
if cs["visit"] == 4:
    cmd += ["--custom-order", cfg["spread"]]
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
        f"--mca oob_tcp_if_include {MPI_NET} --mca btl_tcp_if_include {MPI_NET} "
        f"--mca plm_rsh_args '{MPI_RSH}' "
        f"-x PATH -x LD_LIBRARY_PATH -x ASCEND_HOME_PATH -x ASCEND_OPP_PATH -x ASCEND_AICPU_PATH -x TOOLCHAIN_HOME "
        f"python3 {worker_py} {cfg_json}"
    )
    p = subprocess.run(["bash", "-c", mpi_cmd], capture_output=True, text=True, timeout=240)
    r0_txt = (vdir / "rank-0" / "stdout.log").read_text(errors="replace") if (vdir / "rank-0" / "stdout.log").is_file() else ""
    return {
        "case": cs["id"],
        "rc": p.returncode,
        "verify_full_pass": (p.returncode == 0 and "row_check=full" in r0_txt and "correctness=pass" in r0_txt),
    }


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    report = {"tag": TAG, "build_id": BUILD_ID}
    report["dist_ok"] = apply_patch_build_and_distribute()

    routes_path = RUN_DIR / "routes_ep64.u8"
    if not routes_path.is_file():
        sys.path.insert(0, str(OPT_REPO / "tests" / "moonep_combine_ht"))
        from perf_suite.common.benchmark import generate_routes
        generate_routes(routes_path, 64, 8192, 6, 256)

    spread_path = RUN_DIR / "custom_order_spread.u8"
    spread_path.write_bytes(make_custom_order_spread(64))

    sp_name, workers, worker_ips, pre_status = wait_for_runnable_superpod()
    rank0_ip = worker_ips[0]
    report["selected_superpod"] = sp_name
    report["workers"] = workers
    report["worker_ips"] = worker_ips
    report["rank0_ip"] = rank0_ip
    hostfile = RUN_DIR / "hostfile"
    hostfile.write_text("\n".join(f"{ip} slots=8" for ip in worker_ips) + "\n", encoding="utf-8")

    try:
        kill_train_on_workers(workers)
        for _ in range(12):
            st = check_superpod(workers)
            if all(v == "IDLE" for v in st.values()):
                break
            time.sleep(2)
        if not all(v == "IDLE" for v in st.values()):
            raise RuntimeError(f"Workers not idle after killing train.py: {st}")

        cases = build_cases()
        res = run_batch(cases, hostfile, rank0_ip, routes_path, spread_path, warmup=5, rounds=15, clock_align=1)
        if isinstance(res, dict) and "error" in res:
            report["batch_error"] = res
            report["results"] = []
        else:
            report["results"] = sorted([r for r in res if "med_op_us" in r], key=lambda x: x["med_op_us"])
            report["errors"] = [r for r in res if "error" in r]

        cases_map = {cs["id"]: cs for cs in cases}
        ded64 = [r for r in report["results"] if r["ded"] == 1]
        reuse_sync = [r for r in report["results"] if r["ded"] == 0 and r["ovlp"] == 0]
        reuse_ovlp = [r for r in report["results"] if r["ded"] == 0 and r["ovlp"] == 1]
        verifies = {}
        if ded64:
            verifies["best_ded64"] = run_verify_all("best_ded64", cases_map[ded64[0]["id"]], hostfile, rank0_ip, routes_path, spread_path, 1)
        if reuse_sync:
            verifies["best_reuse_sync"] = run_verify_all("best_reuse_sync", cases_map[reuse_sync[0]["id"]], hostfile, rank0_ip, routes_path, spread_path, 1)
        if reuse_ovlp:
            verifies["best_reuse_ovlp"] = run_verify_all("best_reuse_ovlp", cases_map[reuse_ovlp[0]["id"]], hostfile, rank0_ip, routes_path, spread_path, 1)
        report["verifies"] = verifies
    finally:
        report["train_restored"] = restore_train_on_workers(workers)

    (RUN_DIR / "sweep_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    compact = {
        "tag": report["tag"], "build_id": report["build_id"], "workers": report.get("workers"),
        "rank0_ip": report.get("rank0_ip"),
        "train_restored": report.get("train_restored"),
        "batch_error": report.get("batch_error"),
        "errors": report.get("errors"),
        "results": report.get("results"),
        "verifies": report.get("verifies"),
    }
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
    parser.add_argument("--tag", default="t9_opt4")
    parser.add_argument("--max-wait", type=int, default=1800)
    args, _ = parser.parse_known_args()

    sync_info = sync_repo_to_remote(args.branch, args.commit, BASE_REPO)

    patch_path = Path(__file__).resolve().parent / "t9_opt4.patch"
    patch_bytes = patch_path.read_bytes().replace(b"\r\n", b"\n")
    build_id = f"{args.tag}_{hashlib.sha256(patch_bytes).hexdigest()[:12]}"

    opt_repo = f"/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_{args.tag}"
    install_shared = f"/mnt/sfsturbo/tilexr/workspaces/admin/installs/{args.tag}"
    local_dist = f"/tmp/tilexr/admin/{args.tag}"
    run_dir = f"/mnt/sfsturbo/tilexr/workspaces/admin/runs/{args.tag}"
    remote_patch = f"{run_dir}/t9_opt4.patch"
    remote_runner = f"{run_dir}/run_ep64_opt4.py"

    upload_bytes(patch_bytes, remote_patch, timeout=120)
    upload_bytes(REMOTE_CLUSTER_RUNNER.replace("\r\n", "\n").encode("utf-8"), remote_runner, timeout=120)

    rc, out, err = run_remote_bash(
        f"python3 {remote_runner} {BASE_REPO} {opt_repo} {remote_patch} {install_shared} {local_dist} {run_dir} {args.tag} {build_id} {args.max_wait}\n",
        timeout=2800,
    )
    if rc != 0:
        sys.stderr.write(f"remote rc={rc}\nSTDOUT_TAIL:\n{out[-1800:]}\nSTDERR_TAIL:\n{err[-1800:]}\n")
        sys.exit(rc)
    m = re.search(r"REPORT_JSON_BEGIN\s*(.*?)\s*REPORT_JSON_END", out, re.S)
    if not m:
        sys.stderr.write(f"missing REPORT_JSON_BEGIN\nSTDOUT_TAIL:\n{out[-1800:]}\n")
        sys.exit(2)
    print(json.dumps({"sync": sync_info, "build_id": build_id, "rc": 0, "report": json.loads(m.group(1))}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
