#!/usr/bin/env python3
"""Apply t9_opt1.patch onto TileXR on ModelArts, build+verify host+distribute,
wait for 4+4 cross-superpod idle/train.py nodes, run EP64 64-core sweep + --verify all
detailed profiles on best Dedicated & Reuse winners, and always restore train.py."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

KEY = r"C:\Users\z00813871\.ssh\public_huabei3_fp8.pem"
ENTRY_HOST = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "31586"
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


REMOTE_CLUSTER_RUNNER = r'''#!/usr/bin/env python3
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

TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_PY = f"{TRAIN_DIR}/train.py"
TRAIN_PYTHON = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
REF_ROUTES = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_base/routes_ep64.u8")
REF_ROUTES_FALLBACK = Path("/mnt/sfsturbo/tilexr/workspaces/c00996840/runs/ep32_64_eval/routes/routes_ep64.u8")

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


def make_custom_order_xsp_balanced(world=64):
    """Cross-SuperPod balanced pairwise Latin Square for 32p+32p (4+4 servers).
    Each AIV pair (slot 0, slot 1) simultaneously hits 1 cross-SP server + 1 same-SP server,
    staggered across all source servers and local ranks to eliminate both cross-SP and receiver incast."""
    assert world == 64
    out = bytearray()
    for src in range(64):
        s = src // 8
        l = src % 8
        sp = s // 4
        same = [((s % 4) + d) % 4 + sp * 4 for d in (1, 2, 3)]
        cross = [((s % 4) + k) % 4 + (1 - sp) * 4 for k in range(4)]
        peers = []
        # Pairwise interleave (cross[g], same[g]) for g = 0, 1, 2 -> 3 groups of 16 (50% cross-SP, 50% same-SP)
        for g in range(3):
            cs, ss = cross[g], same[g]
            for j in range(8):
                loc = (l + j) % 8
                peers.append(cs * 8 + loc)
                peers.append(ss * 8 + loc)
        # Tail group of 8 peers: cross[3]
        cs = cross[3]
        for j in range(8):
            peers.append(cs * 8 + (l + j) % 8)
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
# Also build & run pipeline_contract host test if present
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
    def c(cid, intra, inter, reducers, ps, p0, p1, ded, final, chunk=1024, splits=1, visit=0, order_kind="xsp", br=1):
        producers = intra + inter + reducers
        launch = producers + ded * final
        assert producers <= 64 and launch <= 64, cid
        units = inter * ps
        return {
            "id": cid, "intra": intra, "inter": inter, "reducers": reducers,
            "ps": ps, "p0": p0, "p1": p1, "ded": ded, "final": final,
            "chunk": chunk, "splits": splits, "visit": visit, "order_kind": order_kind, "br": br,
            "launch_blocks": launch, "qp_six": units * p0, "qp_two": units * p1,
        }

    batch_16_16 = [
        # Direct apples-to-apples vs baseline winners
        c("R64-g8-s8-r48-reuse64-v3-c2048",    8, 8, 48, 2, 1, 1, 0,  0, chunk=2048, visit=3),
        c("R64-g8-s8-r48-reuse64-v4xsp-c2048", 8, 8, 48, 2, 1, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("R64-g8-s8-r48-reuse64-v4xsp-c1024", 8, 8, 48, 2, 1, 1, 0,  0, chunk=1024, visit=4, order_kind="xsp"),
        c("R64-g4-s8-r52-reuse64-v4xsp-c2048", 4, 8, 52, 2, 1, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("R64-g8-s8-r48-reuse64-v4xsp-c2048-sp2", 8, 8, 48, 2, 1, 1, 0, 0, chunk=2048, splits=2, visit=4, order_kind="xsp"),
        c("D64-g8-s8-r24-ded24-v4loc-c1024",   8, 8, 24, 2, 1, 1, 1, 24, chunk=1024, visit=4, order_kind="loc"),
        c("D64-g8-s8-r24-ded24-v4xsp-c1024",   8, 8, 24, 2, 1, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
        c("D64-g8-s8-r24-ded24-v4xsp-c2048",   8, 8, 24, 2, 1, 1, 1, 24, chunk=2048, visit=4, order_kind="xsp"),
        c("D64-g8-s8-r24-ded24-v4xsp-c512",    8, 8, 24, 2, 1, 1, 1, 24, chunk=512,  visit=4, order_kind="xsp"),
        c("D64-g8-s8-r32-ded16-v4xsp-c1024",   8, 8, 32, 2, 1, 1, 1, 16, chunk=1024, visit=4, order_kind="xsp"),
        c("D64-g8-s8-r20-ded28-v4xsp-c1024",   8, 8, 20, 2, 1, 1, 1, 28, chunk=1024, visit=4, order_kind="xsp"),
        c("D64-g4-s8-r28-ded24-v4xsp-c1024",   4, 8, 28, 2, 1, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
    ]

    batch_32_16 = [
        c("P21-R64-g8-s8-r48-reuse64-v3-c2048",    8, 8, 48, 2, 2, 1, 0,  0, chunk=2048, visit=3),
        c("P21-R64-g8-s8-r48-reuse64-v4xsp-c2048", 8, 8, 48, 2, 2, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("P21-R64-g8-s8-r48-reuse64-v4xsp-c1024", 8, 8, 48, 2, 2, 1, 0,  0, chunk=1024, visit=4, order_kind="xsp"),
        c("P21-D64-g8-s8-r24-ded24-v4xsp-c1024",   8, 8, 24, 2, 2, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
        c("P21-D64-g8-s8-r24-ded24-v4xsp-c2048",   8, 8, 24, 2, 2, 1, 1, 24, chunk=2048, visit=4, order_kind="xsp"),
        c("P21-D64-g8-s8-r24-ded24-v4xsp-c512",    8, 8, 24, 2, 2, 1, 1, 24, chunk=512,  visit=4, order_kind="xsp"),
        c("P21-D64-g8-s8-r20-ded28-v4xsp-c1024",   8, 8, 20, 2, 2, 1, 1, 28, chunk=1024, visit=4, order_kind="xsp"),
        c("P21-D64-g4-s8-r28-ded24-v4xsp-c1024",   4, 8, 28, 2, 2, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
    ]

    batch_48_16 = [
        c("P31-R64-g8-s8-r48-reuse64-v3-c2048",    8,  8, 48, 2, 3, 1, 0,  0, chunk=2048, visit=3),
        c("P31-R64-g8-s8-r48-reuse64-v4xsp-c2048", 8,  8, 48, 2, 3, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("P31-R64-g8-s8-r48-reuse64-v4xsp-c1024", 8,  8, 48, 2, 3, 1, 0,  0, chunk=1024, visit=4, order_kind="xsp"),
        c("P31-R64-g4-s14-r46-reuse64-v4xsp-c2048", 4, 14, 46, 1, 3, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("P31-D64-g8-s8-r24-ded24-v4xsp-c1024",   8,  8, 24, 2, 3, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
        c("P31-D64-g8-s8-r24-ded24-v4xsp-c2048",   8,  8, 24, 2, 3, 1, 1, 24, chunk=2048, visit=4, order_kind="xsp"),
        c("P31-D64-g8-s8-r24-ded24-v4xsp-c512",    8,  8, 24, 2, 3, 1, 1, 24, chunk=512,  visit=4, order_kind="xsp"),
        c("P31-D64-g4-s8-r28-ded24-v4xsp-c1024",   4,  8, 28, 2, 3, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
        c("P31-D64-g4-s14-r24-ded22-v4xsp-c1024",  4, 14, 24, 1, 3, 1, 1, 22, chunk=1024, visit=4, order_kind="xsp"),
    ]

    batch_24_8 = [
        c("S1-P31-R64-g8-s8-r48-reuse64-v4xsp-c2048", 8, 8, 48, 1, 3, 1, 0,  0, chunk=2048, visit=4, order_kind="xsp"),
        c("S1-P31-R64-g8-s8-r48-reuse64-v3-c2048",    8, 8, 48, 1, 3, 1, 0,  0, chunk=2048, visit=3),
        c("S1-P31-D64-g8-s8-r24-ded24-v4xsp-c1024",   8, 8, 24, 1, 3, 1, 1, 24, chunk=1024, visit=4, order_kind="xsp"),
        c("S1-P31-D64-g8-s8-r24-ded24-v4xsp-c2048",   8, 8, 24, 1, 3, 1, 1, 24, chunk=2048, visit=4, order_kind="xsp"),
    ]
    return [
        ("qp_16_16", 16, 16, batch_16_16),
        ("qp_32_16", 32, 16, batch_32_16),
        ("qp_48_16", 48, 16, batch_48_16),
        ("qp_24_8",  24,  8, batch_24_8),
    ]


def run_batch(batch_name, qp_six, qp_two, cases, hostfile, rank0_ip, routes_path, order_paths, warmup=5, rounds=15, clock_align=1):
    bdir = RUN_DIR / batch_name
    bdir.mkdir(parents=True, exist_ok=True)
    iters = warmup + rounds
    worker_py = bdir / "worker.py"
    cfg_json = bdir / "batch_cfg.json"
    cfg_json.write_text(json.dumps({
        "cases": cases, "routes": str(routes_path), "order_paths": {k: str(v) for k, v in order_paths.items()},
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
        toks += ["--custom-order", cfg["order_paths"][cs["order_kind"]]]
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
        (bdir / f"mpi_try{attempt}.log").write_text(p.stdout + "\n---STDERR---\n" + p.stderr, encoding="utf-8")
        if p.returncode == 0:
            break
        r0 = (bdir / "rank-0" / "stdout.log").read_text(errors="replace")[-1500:] if (bdir / "rank-0" / "stdout.log").exists() else ""
        if attempt == 0 and ("clock deadline allgather" in r0 or "SleepAt" in r0):
            time.sleep(3)
            continue
        return {"error": f"mpirun rc={p.returncode}", "mpi_tail": (p.stdout + p.stderr)[-1200:], "r0_tail": r0}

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
        cpu_mhz = 1000.0 if 500.0 <= ratio <= 1500.0 else 50.0
        med_op_us = med_cyc / cpu_mhz
        bw_op_gbs = DATA_BYTES / (med_op_us * 1000.0)
        bw_acl_gbs = DATA_BYTES / (med_acl * 1000.0)
        results.append({
            "id": cid, "ded": cs["ded"], "launch_blocks": cs["launch_blocks"],
            "intra": cs["intra"], "inter": cs["inter"], "reducers": cs["reducers"],
            "final": cs["final"], "ps": cs["ps"], "p0": cs["p0"], "p1": cs["p1"],
            "chunk": cs["chunk"], "splits": cs["splits"], "visit": cs["visit"],
            "order_kind": cs["order_kind"],
            "valid_rounds": valid_rounds,
            "med_op_us": round(med_op_us, 2),
            "min_op_us": round(min(cyc_slowest) / cpu_mhz, 2),
            "med_acl_us": round(med_acl, 2),
            "bw_op_GBs": round(bw_op_gbs, 2),
            "bw_acl_GBs": round(bw_acl_gbs, 2),
            "cycles_per_us_inferred": cpu_mhz,
        })
    return results


def summarize_rank0_trace(pdir, cs, cycles_per_us, round_idx=3):
    for spath in (str(OPT_REPO / "tests" / "moonep_combine_ht"),
                  str(OPT_REPO / "tests" / "moonep_combine_ht" / "perf_suite" / "common")):
        if spath not in sys.path:
            sys.path.insert(0, spath)
    from profile_trace import read_trace_records
    rec_path = pdir / "rank-0" / f"capture.rank0.round{round_idx}.records"
    if not rec_path.is_file():
        return {"error": "records_missing"}
    streams = read_trace_records(rec_path)
    all_ts = [t for recs in streams.values() for _, t in recs]
    if not all_ts:
        return {"error": "empty_records"}
    t0 = min(all_ts)
    intra_n = cs["intra"]
    inter_n = cs["inter"]
    red_n = cs["reducers"]
    # Summarize InterSend lanes (intra_n .. intra_n + inter_n - 1)
    inter_lanes = {}
    for lane in range(intra_n, intra_n + inter_n):
        recs = streams.get(lane, [])
        ev = {}
        for eid, cyc in recs:
            if (eid >> 28) == 14:
                sub = (eid >> 22) & 0x3F
                us = (cyc - t0) / cycles_per_us
                d = ev.setdefault(sub, {"cnt": 0, "first": us, "last": us})
                d["cnt"] += 1
                if us < d["first"]:
                    d["first"] = us
                if us > d["last"]:
                    d["last"] = us
        # Compute pair sums: 34->35 ready_wait, 36->37 flush, 38->39 wqe_build, 40->41 sq_copy, 42->43 bell, 54->53 drain
        # Also gap 37->36 (scalar prep between flushes)
        pairs = {}
        active = {}
        last_37 = None
        gap_37_36 = 0.0
        gap_cnt = 0
        for eid, cyc in recs:
            if (eid >> 28) != 14:
                continue
            sub = (eid >> 22) & 0x3F
            us = (cyc - t0) / cycles_per_us
            if sub in (34, 36, 38, 40, 42, 44, 54):
                if sub == 36 and last_37 is not None:
                    gap_37_36 += (us - last_37)
                    gap_cnt += 1
                active[sub] = us
            elif sub in (35, 37, 39, 41, 43, 45):
                b = sub - 1
                if b in active:
                    pairs[f"{b}_{sub}"] = pairs.get(f"{b}_{sub}", 0.0) + (us - active.pop(b))
                if sub == 37:
                    last_37 = us
            elif sub == 53 and 54 in active:
                pairs["54_53"] = pairs.get("54_53", 0.0) + (us - active.pop(54))
        inter_lanes[f"lane{lane}"] = {
            "start_us": round(ev.get(32, {}).get("first", -1.0), 1),
            "first_wait_us": round(ev.get(34, {}).get("first", -1.0), 1),
            "first_flush_us": round(ev.get(36, {}).get("first", -1.0), 1),
            "end_us": round(ev.get(33, {}).get("last", -1.0), 1),
            "flushes": ev.get(36, {}).get("cnt", 0),
            "ready_wait_us": round(pairs.get("34_35", 0.0), 1),
            "flush_us": round(pairs.get("36_37", 0.0), 1),
            "wqe_build_us": round(pairs.get("38_39", 0.0), 1),
            "sq_copy_us": round(pairs.get("40_41", 0.0), 1),
            "doorbell_us": round(pairs.get("42_43", 0.0), 1),
            "drain_us": round(pairs.get("54_53", 0.0), 1),
            "prep_gaps_us": round(gap_37_36, 1),
            "prep_gaps_cnt": gap_cnt,
        }
    return {
        "r0_span_us": round((max(all_ts) - t0) / cycles_per_us, 1),
        "inter_lane_first": inter_lanes.get(f"lane{intra_n}"),
        "inter_lane_last": inter_lanes.get(f"lane{intra_n + inter_n - 1}"),
    }


def run_detailed_profile(tag_name, cs, hostfile, rank0_ip, routes_path, order_paths, cycles_per_us, clock_align=1):
    pdir = RUN_DIR / f"profile_{tag_name}"
    pdir.mkdir(parents=True, exist_ok=True)
    worker_py = pdir / "prof_worker.py"
    cfg = {
        "cs": cs, "routes": str(routes_path), "order_paths": {k: str(v) for k, v in order_paths.items()},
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
    "--verify", "all",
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
    cmd += ["--custom-order", cfg["order_paths"][cs["order_kind"]]]
if cfg["clock_align"]:
    cmd += ["--clock-align", "1"]
with (rdir / "stdout.log").open("wb") as fh:
    rc = subprocess.run(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
sys.exit(rc)
""", encoding="utf-8")
    for attempt in range(2):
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
        if p.returncode == 0:
            break
        r0 = (pdir / "rank-0" / "stdout.log").read_text(errors="replace")[-800:] if (pdir / "rank-0" / "stdout.log").exists() else ""
        if attempt == 0 and ("SleepAt" in r0 or "clock deadline" in r0):
            time.sleep(3)
            continue
        return {"error": f"profile mpirun rc={p.returncode}", "r0_tail": r0}
    r0_txt = (pdir / "rank-0" / "stdout.log").read_text(errors="replace")
    verify_all_pass = ("row_check=all" in r0_txt and "correctness=pass" in r0_txt)
    trace_sum = summarize_rank0_trace(pdir, cs, cycles_per_us, 3)
    return {"verify_all_pass": verify_all_pass, "trace": trace_sum}


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    report = {"tag": TAG, "build_id": BUILD_ID}
    report["dist_ok"] = apply_patch_build_and_distribute()

    routes_path = RUN_DIR / "routes_ep64.u8"
    if not routes_path.is_file():
        if REF_ROUTES.is_file():
            routes_path.write_bytes(REF_ROUTES.read_bytes())
        elif REF_ROUTES_FALLBACK.is_file():
            routes_path.write_bytes(REF_ROUTES_FALLBACK.read_bytes())
        else:
            sys.path.insert(0, str(OPT_REPO / "tests" / "moonep_combine_ht"))
            from perf_suite.common.benchmark import generate_routes
            generate_routes(routes_path, 64, 8192, 6, 256)

    order_paths = {
        "loc": RUN_DIR / "custom_order_local_first.u8",
        "xsp": RUN_DIR / "custom_order_xsp_balanced.u8",
    }
    order_paths["loc"].write_bytes(make_custom_order_local_first(64))
    order_paths["xsp"].write_bytes(make_custom_order_xsp_balanced(64))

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
            res = run_batch(bname, qs, qt, cases, hostfile, rank0_ip, routes_path, order_paths,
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
                "med_op_us": best_d["med_op_us"],
                "bw_op_GBs": best_d["bw_op_GBs"],
                "profile": run_detailed_profile(
                    "best_ded64", all_cases_map[best_d["id"]], hostfile, rank0_ip,
                    routes_path, order_paths, best_d["cycles_per_us_inferred"], clock_align
                ),
            }
        if reuse64:
            best_r = reuse64[0]
            profiles["best_reuse64"] = {
                "case": best_r["id"],
                "med_op_us": best_r["med_op_us"],
                "bw_op_GBs": best_r["bw_op_GBs"],
                "profile": run_detailed_profile(
                    "best_reuse64", all_cases_map[best_r["id"]], hostfile, rank0_ip,
                    routes_path, order_paths, best_r["cycles_per_us_inferred"], clock_align
                ),
            }
        report["profiles"] = profiles
    finally:
        report["train_restored"] = restore_train_on_workers(workers)

    (RUN_DIR / "sweep_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    compact = {
        "tag": report["tag"],
        "build_id": report["build_id"],
        "selected_superpod": report.get("selected_superpod"),
        "workers": report.get("workers"),
        "clock_align_used": report.get("clock_align_used"),
        "train_restored": report.get("train_restored"),
        "batch_errors": {k: v for k, v in report.items() if k.endswith("_error")},
        "errors": report.get("errors"),
        "results": report.get("results"),
        "profiles": report.get("profiles"),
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
    parser.add_argument("--tag", default="t9_opt1")
    parser.add_argument("--max-wait", type=int, default=1800)
    args, _ = parser.parse_known_args()

    patch_path = Path(__file__).resolve().parent / "t9_opt1.patch"
    patch_bytes = patch_path.read_bytes().replace(b"\r\n", b"\n")
    build_id = f"{args.tag}_{hashlib.sha256(patch_bytes).hexdigest()[:12]}"

    opt_repo = f"/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_{args.tag}"
    install_shared = f"/mnt/sfsturbo/tilexr/workspaces/admin/installs/{args.tag}"
    local_dist = f"/tmp/tilexr/admin/{args.tag}"
    run_dir = f"/mnt/sfsturbo/tilexr/workspaces/admin/runs/{args.tag}"
    remote_patch = f"{run_dir}/t9_opt1.patch"
    remote_runner = f"{run_dir}/run_ep64_opt1.py"

    upload_bytes(patch_bytes, remote_patch, timeout=120)
    upload_bytes(REMOTE_CLUSTER_RUNNER.replace("\r\n", "\n").encode("utf-8"), remote_runner, timeout=120)

    rc, out, err = run_remote_bash(
        f"python3 '{remote_runner}' '{BASE_REPO}' '{opt_repo}' '{remote_patch}' '{install_shared}' '{local_dist}' '{run_dir}' '{args.tag}' '{build_id}' '{args.max_wait}'\n",
        timeout=args.max_wait + 1500,
    )
    m = re.search(r"REPORT_JSON_BEGIN\s*(\{.*?\})\s*REPORT_JSON_END", out, re.S)
    if m:
        print(json.dumps({"build_id": build_id, "rc": rc, "report": json.loads(m.group(1))}, indent=2, ensure_ascii=False))
        sys.exit(0 if rc == 0 else rc)
    sys.stderr.write(f"remote rc={rc}\nSTDOUT_TAIL:\n{out[-2000:]}\nSTDERR_TAIL:\n{err[-2000:]}\n")
    sys.exit(rc if rc != 0 else 1)


if __name__ == "__main__":
    main()
