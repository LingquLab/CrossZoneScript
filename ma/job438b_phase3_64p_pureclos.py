#!/usr/bin/env python3
"""Phase 3 (same single cabinet, 8 workers / 64P): build PR #290 pure-Clos variant and benchmark FM vs pure-Clos."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_ID = "438bc214-cfc9-4924-9c12-4203719058b2"
JOB_NAME = f"ma-job-{JOB_ID}"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261231_143900_{JOB_NAME}"
REPOS_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos"
BARE_REPO_REMOTE = f"{REPOS_DIR}/tilexr-verify-20261229.git"
PR290_FM_INSTALL = f"{REPOS_DIR}/verify-20261229/pr290-off/install"
PURECLOS_INSTALL = f"{REPOS_DIR}/verify-20261231/pr290-pureclos/install"
HARNESS_SRC = f"{REPOS_DIR}/a5_clock_multi.cpp"
LOCAL_TMP = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
LOG_DIR = f"{RUN_DIR}/nodes/worker-0/logs"
TARGET_SHA = "fd946429e7aac143933b5fb29827b528667ddc5c"

JOB_TEXT = """作业ID
438bc214-cfc9-4924-9c12-4203719058b2
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31837
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

REMOTE_BUILD_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export TILEXR_SOC_NAME=ascend950
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
export ASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}"
if [ ! -r "${ASCEND_DRIVER_PATH}/kernel/inc" ] && [ -d "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" ]; then
  mkdir -p "${SHIM_DIR}/kernel" "${SHIM_DIR}/lib64"
  ln -sfn "${ASCEND_HOME_PATH}/aarch64-linux/include/driver" "${SHIM_DIR}/kernel/inc"
  ln -sfn "${ASCEND_DRIVER_PATH}/lib64/driver" "${SHIM_DIR}/lib64/driver"
  if [ -d "${ASCEND_DRIVER_PATH}/lib64/common" ]; then
    ln -sfn "${ASCEND_DRIVER_PATH}/lib64/common" "${SHIM_DIR}/lib64/common"
  fi
  export ASCEND_DRIVER_PATH="${SHIM_DIR}"
fi
cmake -S "${SRC_DIR}" -B "${BDIR}" -GNinja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${STAGE_INSTALL}" -DCMAKE_INSTALL_LIBDIR=lib \
  -DTILEXR_DIAGNOSTICS_SOC_TYPE=ascend950 \
  -DTILEXR_COLLECTIVES_SOC_TYPE=ascend950 \
  -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_TESTS=ON \
  -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
  -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF \
  -DASCEND_HOME_PATH="${ASCEND_HOME_PATH}" -DASCEND_DRIVER_PATH="${ASCEND_DRIVER_PATH}"
cmake --build "${BDIR}" -j 64
cmake --install "${BDIR}"
mkdir -p "${STAGE_INSTALL}/bin"
if [ -x "${BDIR}/tests/collectives/tilexr_collective_perf" ]; then
  cp -f "${BDIR}/tests/collectives/tilexr_collective_perf" "${STAGE_INSTALL}/bin/tilexr_collective_perf"
else
  echo "MISSING_BIN=tilexr_collective_perf" >&2
  exit 2
fi
for req in \
  "${STAGE_INSTALL}/lib/libtile-comm.so" \
  "${STAGE_INSTALL}/lib/libtilexr-diagnostics.so" \
  "${STAGE_INSTALL}/lib/libtilexr-collectives.so" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_alltoall_a5_kernel_128.o" \
  "${STAGE_INSTALL}/lib/tilexr/kernels/tilexr_diagnostics_op.o" \
  "${STAGE_INSTALL}/bin/tilexr_collective_perf"; do
  test -f "${req}" || { echo "MISSING_ARTIFACT=${req}" >&2; exit 3; }
done
"""

REMOTE_HARNESS_SH = r"""set -euo pipefail
source /usr/local/Ascend/cann-9.2.2/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2
g++ -std=c++17 -O2 \
  -I"${STAGE_INSTALL}/include" \
  -I"${ASCEND_HOME_PATH}/aarch64-linux/include" \
  "${HARNESS_SRC}" \
  -L"${STAGE_INSTALL}/lib" \
  -L"${ASCEND_HOME_PATH}/aarch64-linux/lib64" \
  -Wl,-rpath,"${FINAL_INSTALL}/lib" \
  -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lruntime -pthread \
  -o "${STAGE_INSTALL}/bin/a5_clock_multi"
"""

NODE_RUNNER_PY = r"""import json, os, shutil, subprocess, time

bin_path = NCFG["bin_path"]
lib_dir = NCFG["lib_dir"]
local_tmp = NCFG["local_tmp"]
node_idx = NCFG["node_idx"]
rank_size = NCFG["rank_size"]
case_name = NCFG["case_name"]
nbytes = NCFG["bytes"]
warmup = NCFG["warmup"]
iters = NCFG["iters"]
schedules = NCFG["schedules"]
env_extra = NCFG["env_extra"]
shared_log_dir = NCFG["shared_log_dir"]

env_dump = subprocess.check_output(
    ["bash", "-lc", "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 && env -0"],
    timeout=30,
).decode("utf-8", errors="replace")
base_env = {}
for item in env_dump.split("\0"):
    if "=" in item:
        k, v = item.split("=", 1)
        base_env[k] = v
base_env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
base_env["ASCEND_PROCESS_LOG_PATH"] = os.path.join(local_tmp, "runtime_logs")
base_env["ASCEND_CACHE_PATH"] = os.path.join(local_tmp, "jit_cache")
base_env["PYTHONPYCACHEPREFIX"] = os.path.join(local_tmp, "pycache")
base_env["LD_LIBRARY_PATH"] = lib_dir + (":" + base_env["LD_LIBRARY_PATH"] if base_env.get("LD_LIBRARY_PATH") else "")
base_env["TILEXR_ENABLE_SDMA"] = "1"
base_env["TILEXR_ENABLE_CREDIT_IPC"] = "1"
base_env["TILEXR_UDMA_SHARED_QP_COUNT"] = "39"
base_env["TILEXR_A5_NO_CREDIT"] = "1"
base_env["TILEXR_A5_OVERLAP_COPY"] = "1"
base_env["TILEXR_A5_SDMA_OPT"] = "2"
base_env["TILEXR_A5_SEND_WINDOW"] = "1"
base_env["TILEXR_A5_PRIMARY_1024"] = "765"
for k, v in env_extra.items():
    base_env[k] = str(v)

case_log_dir = os.path.join(local_tmp, "runtime_logs", "p3_64p_" + case_name)
if os.path.exists(case_log_dir):
    shutil.rmtree(case_log_dir)
os.makedirs(case_log_dir, exist_ok=True)
os.makedirs(shared_log_dir, exist_ok=True)

procs = []
fhs = []
for r_local in range(8):
    grank = node_idx * 8 + r_local
    fh = open(os.path.join(case_log_dir, "rank" + str(grank) + ".log"), "w", encoding="utf-8")
    fhs.append(fh)
    cmd = [
        bin_path,
        "--rank", str(grank),
        "--rank-size", str(rank_size),
        "--device-id", str(r_local),
        "--bytes", str(nbytes),
        "--warmup", str(warmup),
        "--iters", str(iters),
        "--check", "1",
        "--schedules", schedules,
    ]
    procs.append(subprocess.Popen(cmd, env=base_env, stdout=fh, stderr=subprocess.STDOUT))

deadline = time.monotonic() + 150.0
timed_out = False
while True:
    alive = [p for p in procs if p.poll() is None]
    if not alive:
        break
    if time.monotonic() > deadline:
        timed_out = True
        for p in alive:
            p.kill()
        break
    time.sleep(0.25)

rcs = []
for p in procs:
    try:
        rcs.append(p.wait(timeout=5))
    except subprocess.TimeoutExpired:
        p.kill()
        rcs.append(-9)
for fh in fhs:
    fh.close()

clock_lines = []
rank0_tail = []
for r_local in range(8):
    grank = node_idx * 8 + r_local
    lpath = os.path.join(case_log_dir, "rank" + str(grank) + ".log")
    txt = open(lpath, "r", encoding="utf-8", errors="replace").read()
    if grank == 0:
        rank0_tail = txt.splitlines()[-12:]
        shutil.copy2(lpath, os.path.join(shared_log_dir, "rank0.log"))
        for ln in txt.splitlines():
            if "CLOCK_RES " in ln:
                clock_lines.append(ln.strip()[:220])
    if rcs[r_local] != 0:
        shutil.copy2(lpath, os.path.join(shared_log_dir, "rank" + str(grank) + ".log"))

print("__NODE_JSON__" + json.dumps({
    "node_idx": node_idx,
    "rcs": rcs,
    "timed_out": timed_out,
    "clock_lines": clock_lines,
    "rank0_tail": rank0_tail,
}, ensure_ascii=False))
"""

ORCH_PY = r"""import concurrent.futures, json, os, re, shutil, subprocess, time

t_global = time.monotonic()
job_name = CFG["job_name"]
run_dir = CFG["run_dir"]
local_tmp = CFG["local_tmp"]
log_dir = CFG["log_dir"]
bare_repo = CFG["bare_repo"]
target_sha = CFG["target_sha"]
pr290_fm_install = CFG["pr290_fm_install"]
pureclos_install = CFG["pureclos_install"]
harness_src = CFG["harness_src"]
build_sh = CFG["build_sh"]
harness_sh = CFG["harness_sh"]
node_runner = CFG["node_runner"]

def host_of(idx):
    return job_name + "-worker-" + str(idx) + "." + job_name

def parse_npu(text):
    in_proc = False
    cnt = 0
    for raw in text.splitlines():
        s = raw.strip()
        if "Process id" in s:
            in_proc = True
            continue
        if in_proc and s.startswith("|") and "No running processes" not in s and not s.startswith("|=") and not s.startswith("+"):
            toks = [t.strip() for t in s.strip("|").split("|")]
            if len(toks) >= 3 and re.search(r"\d", toks[0]) and toks[1].isdigit():
                cnt += 1
    return cnt

def run_on_worker(idx, cmd, timeout=30, stdin_text=None):
    if idx == 0:
        return subprocess.run(["bash", "-lc", cmd], input=stdin_text, capture_output=True, text=True, timeout=timeout)
    ssh_cmd = [
        "ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR", "root@" + host_of(idx), cmd,
    ]
    if stdin_text is None:
        ssh_cmd.insert(1, "-n")
    return subprocess.run(ssh_cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout)

def check_occ(idx):
    try:
        p = run_on_worker(idx, "timeout 8 npu-smi info", timeout=20)
    except subprocess.TimeoutExpired:
        return idx, -1
    if p.returncode != 0:
        return idx, -2
    return idx, parse_npu(p.stdout)

candidates = [
    {"chassis": 5, "workers": [10, 15, 9, 12, 13, 8, 11, 14], "server_index": [40, 41, 42, 43, 44, 45, 46, 47]},
    {"chassis": 15, "workers": [5, 6, 1, 2, 0, 4, 7, 3], "server_index": [120, 121, 122, 123, 124, 125, 126, 127]},
]

def inspect_busy(idx, occ_val):
    try:
        p = run_on_worker(idx, "timeout 8 npu-smi info", timeout=20)
    except subprocess.TimeoutExpired:
        return {"occ": occ_val, "err": "npu_smi_timeout"}
    if p.returncode != 0 or occ_val < 0:
        return {"occ": occ_val, "rc": p.returncode, "stderr": (p.stderr or "")[:120].strip()}
    pids = []
    in_proc = False
    for raw in p.stdout.splitlines():
        s = raw.strip()
        if "Process id" in s:
            in_proc = True
            continue
        if in_proc and s.startswith("|") and "No running processes" not in s and not s.startswith("|=") and not s.startswith("+"):
            toks = [t.strip() for t in s.strip("|").split("|")]
            if len(toks) >= 3 and re.search(r"\d", toks[0]) and toks[1].isdigit():
                if toks[1] not in pids:
                    pids.append(toks[1])
    if not pids:
        return {"occ": occ_val, "pids": []}
    ps_cmd = "ps -p " + ",".join(pids[:16]) + " -o pid=,ppid=,user=,etime=,comm=,args="
    pp = run_on_worker(idx, ps_cmd, timeout=20)
    procs = []
    for ln in (pp.stdout or "").splitlines()[:8]:
        parts = ln.strip().split(None, 5)
        if len(parts) >= 6:
            procs.append({"pid": parts[0], "ppid": parts[1], "user": parts[2], "etime": parts[3], "comm": parts[4], "cmd": parts[5][:140]})
        elif ln.strip():
            procs.append({"raw": ln.strip()[:140]})
    return {"occ": occ_val, "procs": procs}

selected = None
occ_all = {}
last_checks = {}
for attempt in range(4):
    if attempt > 0:
        time.sleep(10.0)
    occ_all = {}
    last_checks = {}
    for cand in candidates:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            checks = dict(ex.map(check_occ, cand["workers"]))
        last_checks.update(checks)
        occ_all["chassis_" + str(cand["chassis"])] = {"worker-" + str(k): v for k, v in checks.items()}
        if all(v == 0 for v in checks.values()):
            selected = cand
            break
    if selected is not None:
        break

if selected is None:
    busy_idxs = [(idx, v) for idx, v in sorted(last_checks.items()) if v != 0]
    busy_details = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(inspect_busy, idx, v): idx for idx, v in busy_idxs}
        for fut in concurrent.futures.as_completed(futs):
            idx = futs[fut]
            try:
                busy_details["worker-" + str(idx)] = fut.result()
            except Exception as exc:
                busy_details["worker-" + str(idx)] = {"err": type(exc).__name__ + ": " + str(exc)[:100]}
    print("__MA_JSON__" + json.dumps({"ok": False, "stage": "select_cabinet", "error": "no_idle_cabinet", "occupancy": occ_all, "busy_details": busy_details}, ensure_ascii=False))
    raise SystemExit(0)

wlist = selected["workers"]
ip_proc = run_on_worker(wlist[0], "hostname -I", timeout=20)
ip_candidates = [tok for tok in (ip_proc.stdout or "").split() if tok.startswith("4.")]
if not ip_candidates:
    print("__MA_JSON__" + json.dumps({"ok": False, "stage": "rank0_ip", "error": "no_4x_ip", "raw": (ip_proc.stdout or "")[:200]}, ensure_ascii=False))
    raise SystemExit(0)
rank0_ip = ip_candidates[0]

# Stage A: idempotent pure-Clos build on worker-0
marker_path = os.path.join(pureclos_install, ".pureclos_v1_ready")
pureclos_bin = os.path.join(pureclos_install, "bin", "a5_clock_multi")
build_info = {"reused": False, "ok": False, "elapsed_s": 0.0}
if os.path.isfile(marker_path) and os.path.isfile(pureclos_bin):
    build_info["reused"] = True
    build_info["ok"] = True
else:
    tb0 = time.monotonic()
    build_root = os.path.join(local_tmp, "build")
    src_dir = os.path.join(build_root, "src-pr290-pureclos")
    bdir = os.path.join(build_root, "build-pr290-pureclos")
    stage_install = os.path.join(build_root, "install-pr290-pureclos")
    shim_dir = os.path.join(local_tmp, "driver-shim")
    os.makedirs(build_root, exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)
    os.makedirs(os.path.dirname(pureclos_install), exist_ok=True)
    for p in (src_dir, bdir, stage_install):
        if os.path.exists(p):
            shutil.rmtree(p)
    try:
        subprocess.run(["git", "clone", "--shared", "--no-checkout", bare_repo, src_dir], check=True, capture_output=True, text=True, timeout=60)
        subprocess.run(["git", "-C", src_dir, "checkout", "--detach", target_sha], check=True, capture_output=True, text=True, timeout=60)
        head = subprocess.check_output(["git", "-C", src_dir, "rev-parse", "HEAD"], text=True, timeout=30).strip()
        if head != target_sha:
            raise RuntimeError("HEAD mismatch: " + head + " != " + target_sha)
    except Exception as exc:
        print("__MA_JSON__" + json.dumps({"ok": False, "stage": "git_checkout", "error": type(exc).__name__ + ": " + str(exc)[-240:]}, ensure_ascii=False))
        raise SystemExit(0)

    kpath = os.path.join(src_dir, "src", "collectives", "kernels", "tilexr_alltoall_a5_kernel.cpp")
    with open(kpath, "r", encoding="utf-8") as kf:
        src_txt = kf.read()

    replacements = [
        (
            "send_route",
            "    const bool crossNode = ctx.rank / TileXRGrouped::kRanksPerNode !=\n"
            "        peer / TileXRGrouped::kRanksPerNode;\n"
            "    const uint32_t directQp = TileXRGrouped::DirectQp(\n"
            "        ctx.rank, peer, ctx.registry->qpCount);\n"
            "    const uint32_t qp = !crossNode && route == 0U &&\n"
            "        directQp < ctx.registry->qpCount ? directQp :\n"
            "        (route == 0U ? ctx.primaryQp : ctx.secondaryQp) + lane;",
            "    const uint32_t qp = (route == 0U ? ctx.primaryQp : ctx.secondaryQp) + lane;",
            1,
        ),
        (
            "cross_node_4sp",
            "    const bool crossNode = ctx.rank / TileXRGrouped::kRanksPerNode !=\n"
            "        peer / TileXRGrouped::kRanksPerNode;",
            "    const bool crossNode = true;",
            3,
        ),
        (
            "cross_node_12sp",
            "            const bool crossNode = ctx.rank / TileXRGrouped::kRanksPerNode !=\n"
            "                peer / TileXRGrouped::kRanksPerNode;",
            "            const bool crossNode = true;",
            1,
        ),
        (
            "disable_helper_sender",
            "        if (!sendFailed && !ctx.firstInvocation && ctx.sdmaOpt >= 2U && route == 1U) {",
            "        if (false && !sendFailed && !ctx.firstInvocation && ctx.sdmaOpt >= 2U && route == 1U) {",
            1,
        ),
        (
            "disable_helper_recv",
            "            const bool helperTail = ctx.sdmaOpt >= 2U && !ctx.firstInvocation;",
            "            const bool helperTail = false;",
            1,
        ),
    ]
    patch_counts = {}
    for label, old, new, expected in replacements:
        cnt = src_txt.count(old)
        patch_counts[label] = cnt
        if cnt != expected:
            print("__MA_JSON__" + json.dumps({"ok": False, "stage": "patch_kernel", "error": label + "_count_" + str(cnt) + "_expected_" + str(expected)}, ensure_ascii=False))
            raise SystemExit(0)
        src_txt = src_txt.replace(old, new, expected)
    if "TileXRGrouped::DirectQp" in src_txt:
        print("__MA_JSON__" + json.dumps({"ok": False, "stage": "patch_kernel", "error": "direct_qp_still_present"}, ensure_ascii=False))
        raise SystemExit(0)
    with open(kpath, "w", encoding="utf-8") as kf:
        kf.write(src_txt)

    log_path = os.path.join(log_dir, "build_pr290_pureclos.log")
    benv = dict(os.environ)
    benv.update({
        "SRC_DIR": src_dir,
        "BDIR": bdir,
        "STAGE_INSTALL": stage_install,
        "FINAL_INSTALL": pureclos_install,
        "SHIM_DIR": shim_dir,
        "HARNESS_SRC": harness_src,
    })
    with open(log_path, "w", encoding="utf-8") as lf:
        bp = subprocess.run(["bash", "-lc", build_sh], env=benv, stdout=lf, stderr=subprocess.STDOUT, timeout=220)
    if bp.returncode != 0:
        tail = open(log_path, "r", encoding="utf-8", errors="replace").read().splitlines()[-15:]
        print("__MA_JSON__" + json.dumps({"ok": False, "stage": "cmake_build", "rc": bp.returncode, "log_tail": tail}, ensure_ascii=False))
        raise SystemExit(0)

    hp = subprocess.run(["bash", "-lc", harness_sh], env=benv, capture_output=True, text=True, timeout=60)
    if hp.returncode != 0:
        print("__MA_JSON__" + json.dumps({"ok": False, "stage": "build_harness", "rc": hp.returncode, "err": (hp.stderr or hp.stdout)[-300:]}, ensure_ascii=False))
        raise SystemExit(0)

    with open(os.path.join(stage_install, ".pureclos_v1_ready"), "w", encoding="utf-8") as mf:
        mf.write(target_sha + "\npureclos_v1\n")

    final_tmp = pureclos_install + ".tmp"
    final_old = pureclos_install + ".old"
    for p in (final_tmp, final_old):
        if os.path.exists(p):
            shutil.rmtree(p)
    shutil.copytree(stage_install, final_tmp, symlinks=True)
    if os.path.exists(pureclos_install):
        os.rename(pureclos_install, final_old)
    os.rename(final_tmp, pureclos_install)
    if os.path.exists(final_old):
        shutil.rmtree(final_old)
    build_info = {"reused": False, "ok": True, "patch_counts": patch_counts, "elapsed_s": round(time.monotonic() - tb0, 2)}

def refresh_nfs(idx):
    cmd = (
        f"ls '{pureclos_install}/bin' '{pureclos_install}/lib' "
        f"'{pr290_fm_install}/bin' '{pr290_fm_install}/lib' >/dev/null"
    )
    p = run_on_worker(idx, cmd, timeout=20)
    return p.returncode == 0

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    refreshed = sum(1 for ok in ex.map(refresh_nfs, wlist) if ok)

mb = 1024 * 1024
cases = [
    ("fm_64p_128m", pr290_fm_install, "3", "2", 128 * mb, "0:0:0,205:205:135,195:195:130,190:190:125"),
    ("fm_64p_256m", pr290_fm_install, "3", "2", 256 * mb, "0:0:0,375:375:225,365:365:215,355:355:210"),
    ("fm_64p_512m", pr290_fm_install, "3", "4", 512 * mb, "0:0:0,730:730:415,720:720:405,710:710:395"),
    ("fm_64p_1g", pr290_fm_install, "3", "4", 1024 * mb, "0:0:0,1450:1450:800,1420:1420:780,1400:1400:765,1395:1395:755"),
    ("pureclos_64p_128m", pureclos_install, "3", "2", 128 * mb, "0:0:0,220:220:210,205:205:195,195:195:185,185:185:175"),
    ("pureclos_64p_256m", pureclos_install, "3", "2", 256 * mb, "0:0:0,400:400:380,380:380:360,365:365:345,355:355:335"),
    ("pureclos_64p_512m", pureclos_install, "3", "4", 512 * mb, "0:0:0,790:790:750,760:760:720,735:735:700,715:715:680"),
    ("pureclos_64p_1g_il3", pureclos_install, "3", "4", 1024 * mb, "0:0:0,1560:1560:1480,1500:1500:1420,1460:1460:1380,1430:1430:1350,1400:1400:1320"),
    ("pureclos_64p_1g_il0", pureclos_install, "0", "4", 1024 * mb, "0:0:0,1560:1560:1480,1480:1480:1400,1430:1430:1350"),
]

def run_node(node_idx, widx, spec, port):
    name, inst, il, chunks, nbytes, scheds = spec
    ncfg = {
        "bin_path": os.path.join(inst, "bin", "a5_clock_multi"),
        "lib_dir": os.path.join(inst, "lib"),
        "local_tmp": local_tmp,
        "node_idx": node_idx,
        "rank_size": 64,
        "case_name": name,
        "bytes": nbytes,
        "warmup": 2,
        "iters": 10,
        "schedules": scheds,
        "env_extra": {
            "TILEXR_COMM_ID": rank0_ip + ":" + str(port),
            "TILEXR_A5_INTERLEAVE": il,
            "TILEXR_A5_SDMA_CHUNKS": chunks,
        },
        "shared_log_dir": os.path.join(run_dir, "nodes", "worker-" + str(widx), "logs", "p3_64p_" + name),
    }
    script = "import json\nNCFG = json.loads(" + json.dumps(json.dumps(ncfg)) + ")\n" + node_runner
    try:
        p = run_on_worker(widx, "python3 -", timeout=170, stdin_text=script)
    except subprocess.TimeoutExpired:
        return {"node_idx": node_idx, "worker": widx, "ok": False, "err": "ssh_timeout_170s"}
    lines = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("__NODE_JSON__")]
    if not lines:
        return {"node_idx": node_idx, "worker": widx, "ok": False, "rc": p.returncode, "err": (p.stderr or "")[-200:]}
    obj = json.loads(lines[-1][len("__NODE_JSON__"):])
    obj["worker"] = widx
    rcs = obj.get("rcs") or []
    obj["ok"] = (not obj.get("timed_out")) and len(rcs) == 8 and all(r == 0 for r in rcs)
    return obj

summary_path = os.path.join(run_dir, "summary", "64p_same_cabinet_fm_vs_pureclos.json")
os.makedirs(os.path.dirname(summary_path), exist_ok=True)

results = []
all_ok = True
budget_exceeded = False
for idx, spec in enumerate(cases):
    if time.monotonic() - t_global > 480.0:
        budget_exceeded = True
        all_ok = False
        break
    name, inst, il, chunks, nbytes, scheds = spec
    port = 29500 + idx * 10
    tc0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(run_node, ni, wi, spec, port) for ni, wi in enumerate(wlist)]
        nres = sorted([f.result() for f in futs], key=lambda x: x["node_idx"])
    elapsed = round(time.monotonic() - tc0, 2)
    nodes_ok = all(r.get("ok") for r in nres)
    clines = []
    for r in nres:
        if r["node_idx"] == 0:
            clines = r.get("clock_lines") or []
    has_clean_row = any(
        re.search(r"\bfails=0\b", l) and re.search(r"\berrs=0\b", l)
        for l in clines
    )
    any_nonzero_err = False
    for l in clines:
        m = re.search(r"\berrs=(\d+)\b", l)
        if m and int(m.group(1)) != 0:
            any_nonzero_err = True
    case_ok = nodes_ok and has_clean_row and (not any_nonzero_err)
    rec = {
        "name": name,
        "variant": "pureclos" if inst == pureclos_install else "fm",
        "il": int(il),
        "chunks": int(chunks),
        "bytes": nbytes,
        "elapsed_s": elapsed,
        "node_rcs": {str(r["worker"]): r.get("rcs", r.get("err")) for r in nres},
        "clock_lines": clines,
        "ok": case_ok,
    }
    if not case_ok:
        all_ok = False
        r0 = next((r for r in nres if r["node_idx"] == 0), {})
        rec["rank0_tail"] = (r0.get("rank0_tail") or [])[-8:]
    results.append(rec)

    report = {
        "ok": all_ok,
        "chassis": selected["chassis"],
        "workers": wlist,
        "server_index": selected["server_index"],
        "rank0_ip": rank0_ip,
        "occupancy": occ_all,
        "build": build_info,
        "nfs_refreshed": refreshed,
        "budget_exceeded": budget_exceeded,
        "elapsed_s": round(time.monotonic() - t_global, 2),
        "summary_path": summary_path,
        "cases": results,
    }
    with open(summary_path, "w", encoding="utf-8") as sf:
        json.dump(report, sf, ensure_ascii=False, indent=2)
    time.sleep(0.8)

report = {
    "ok": all_ok,
    "chassis": selected["chassis"],
    "workers": wlist,
    "server_index": selected["server_index"],
    "rank0_ip": rank0_ip,
    "occupancy": occ_all,
    "build": build_info,
    "nfs_refreshed": refreshed,
    "budget_exceeded": budget_exceeded,
    "elapsed_s": round(time.monotonic() - t_global, 2),
    "summary_path": summary_path,
    "cases": results,
}
with open(summary_path, "w", encoding="utf-8") as sf:
    json.dump(report, sf, ensure_ascii=False, indent=2)
print("__MA_JSON__" + json.dumps(report, ensure_ascii=False))
"""


def _clean(value: object, limit: int = 300, key_file: Path | None = None) -> str:
    text = str(value or "")
    scrubs: list[str] = [str(EXTRA_KEY_DIR), str(EXTRA_KEY_DIR).replace("\\", "/")]
    if key_file is not None:
        scrubs.extend([str(key_file), str(key_file).replace("\\", "/"), key_file.name])
    for needle in scrubs:
        if needle:
            text = text.replace(needle, "<key>")
    text = CTRL_RE.sub(" ", text).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()[:limit]


def _find_key(key_name: str) -> Path | None:
    search_dirs: list[Path] = [EXTRA_KEY_DIR, Path.home() / ".ssh"]
    up = os.environ.get("USERPROFILE")
    if up:
        alt = Path(up) / ".ssh"
        if alt not in search_dirs:
            search_dirs.append(alt)
    found = modelarts_workers.find_private_key(key_name, search_dirs)
    if found is not None:
        return found
    if not EXTRA_KEY_DIR.is_dir():
        return None
    files = [p for p in sorted(EXTRA_KEY_DIR.iterdir()) if p.is_file() and not p.name.lower().endswith(".pub")]
    pems = [p for p in files if p.name.lower().endswith(".pem")]
    for p in files:
        ln = p.name.lower()
        if "huabei3" in ln and "fp8" in ln:
            return p
    for p in files:
        if "huabei3" in p.name.lower():
            return p
    if len(pems) == 1:
        return pems[0]
    return None


def _emit_err(payload: dict) -> int:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > 2400:
        raw = raw.encode("utf-8")[:2400].decode("utf-8", errors="ignore")
    sys.stderr.write(raw + "\n")
    sys.stderr.flush()
    return 1


def _sanitize_obj(obj: object, key_file: Path | None) -> object:
    if isinstance(obj, str):
        return _clean(obj, 4000, key_file)
    if isinstance(obj, list):
        return [_sanitize_obj(x, key_file) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _sanitize_obj(v, key_file) for k, v in obj.items()}
    return obj


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    cfg = {
        "job_name": JOB_NAME,
        "run_dir": RUN_DIR,
        "local_tmp": LOCAL_TMP,
        "log_dir": LOG_DIR,
        "bare_repo": BARE_REPO_REMOTE,
        "target_sha": TARGET_SHA,
        "pr290_fm_install": PR290_FM_INSTALL,
        "pureclos_install": PURECLOS_INSTALL,
        "harness_src": HARNESS_SRC,
        "build_sh": REMOTE_BUILD_SH,
        "harness_sh": REMOTE_HARNESS_SH,
        "node_runner": NODE_RUNNER_PY,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + ORCH_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=520)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "p3_64p_pureclos", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    res = _sanitize_obj(res, key_file)
    assert isinstance(res, dict)
    if not res.get("ok"):
        compact = {
            "ok": False,
            "stage": res.get("stage"),
            "error": res.get("error"),
            "chassis": res.get("chassis"),
            "summary_path": res.get("summary_path"),
            "budget_exceeded": res.get("budget_exceeded"),
            "occupancy": res.get("occupancy"),
            "busy_details": res.get("busy_details"),
            "build": res.get("build"),
            "cases": [
                {
                    "name": c.get("name"),
                    "ok": c.get("ok"),
                    "clock_lines": c.get("clock_lines"),
                    "tail": (c.get("rank0_tail") or [])[-3:] if not c.get("ok") else [],
                }
                for c in (res.get("cases") or [])
            ],
        }
        return _emit_err(compact)

    out = json.dumps(res, ensure_ascii=False)
    if len(out.encode("utf-8")) > 48000:
        out = json.dumps({
            "ok": True,
            "chassis": res.get("chassis"),
            "workers": res.get("workers"),
            "server_index": res.get("server_index"),
            "rank0_ip": res.get("rank0_ip"),
            "build": res.get("build"),
            "summary_path": res.get("summary_path"),
            "elapsed_s": res.get("elapsed_s"),
            "cases": [
                {"name": c.get("name"), "ok": c.get("ok"), "bytes": c.get("bytes"), "il": c.get("il"), "clock_lines": c.get("clock_lines")}
                for c in (res.get("cases") or [])
            ],
        }, ensure_ascii=False)
    sys.stdout.write(out + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
