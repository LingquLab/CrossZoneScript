#!/usr/bin/env python3
"""Phase 3B: poll up to 5 min for clean dual-cabinet nodes and verify remaining 6 PR #290/#294/#297 cases."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

SCRIPT_DIR = str(Path(__file__).resolve().parent)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import modelarts_workers  # noqa: E402

EXTRA_KEY_DIR = Path(r"D:\work\盘古训练关键问题\pem")
WIN_USER = "l00826879"
JOB_NAME = "ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261229_155616_{JOB_NAME}"
VERIFY_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261229"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
RESULT_PATH = f"{RUN_DIR}/nodes/worker-0/results/pr290_294_297_phase3b.json"
PROF_OUT_DIR = f"{RUN_DIR}/nodes/worker-0/results/prof_pr297_3b"

JOB_TEXT = """作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

NODE_LAUNCHER_PY = r"""import os, shutil, subprocess, sys, time

install_dir = NCFG["install_dir"]
local_tmp = NCFG["local_tmp"]
node_idx = NCFG["node_idx"]
rank_size = NCFG["rank_size"]
case_name = NCFG["case_name"]
nbytes = NCFG["bytes"]
warmup = NCFG["warmup"]
iters = NCFG["iters"]
sched = NCFG["sched"]
prof_rounds = NCFG["prof_rounds"]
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
base_env["LD_LIBRARY_PATH"] = os.path.join(install_dir, "lib") + (":" + base_env["LD_LIBRARY_PATH"] if base_env.get("LD_LIBRARY_PATH") else "")
base_env["TILEXR_ENABLE_SDMA"] = "1"
base_env["TILEXR_ENABLE_CREDIT_IPC"] = "1"
base_env["TILEXR_UDMA_SHARED_QP_COUNT"] = "39"
for k, v in env_extra.items():
    base_env[k] = str(v)

subprocess.run(["bash", "-lc", "ls '" + install_dir + "/bin/a5_clock_multi' '" + install_dir + "/lib' >/dev/null"], check=True)
case_log_dir = os.path.join(local_tmp, "runtime_logs", "p3a_" + case_name)
if os.path.exists(case_log_dir):
    shutil.rmtree(case_log_dir)
os.makedirs(case_log_dir, exist_ok=True)
os.makedirs(shared_log_dir, exist_ok=True)

bin_path = os.path.join(install_dir, "bin", "a5_clock_multi")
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
        "--schedules", sched,
    ]
    if prof_rounds:
        cmd.extend(["--prof-rounds", prof_rounds])
    procs.append(subprocess.Popen(cmd, env=base_env, stdout=fh, stderr=subprocess.STDOUT))

deadline = time.monotonic() + 120.0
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

if node_idx == 0:
    shutil.copy2(os.path.join(case_log_dir, "rank0.log"), os.path.join(shared_log_dir, case_name + "_rank0.log"))

if timed_out or any(rc != 0 for rc in rcs):
    sys.stderr.write("rcs=" + str(rcs) + " timed_out=" + str(timed_out) + "\n")
    raise SystemExit(1)
time.sleep(0.5)
print("NODE_OK")
"""

WORKER_CHECK_PY = r"""import json, os, subprocess

TARGET = "/tmp/tilexr/l00826879/train_keepalive.py"

def parse_npu_rows(text):
    in_proc = False
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            body = line.strip("|")
            if "No running processes" in body:
                continue
            toks = body.replace("|", " ").split()
            if len(toks) >= 3 and toks[0].isdigit() and toks[1].isdigit():
                rows.append((int(toks[0]), int(toks[1])))
    return rows

def read_cmdline(pid):
    try:
        with open("/proc/" + str(pid) + "/cmdline", "rb") as f:
            return f.read().decode("utf-8", errors="ignore").replace("\x00", " ").strip()
    except OSError:
        return ""

def main():
    npu = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if npu.returncode != 0:
        print(json.dumps({"ok": False, "error": "npu_smi_rc_" + str(npu.returncode)}))
        return
    rows = parse_npu_rows(npu.stdout)
    ps = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, timeout=10)
    pmap = {}
    if ps.returncode == 0:
        for ln in ps.stdout.splitlines():
            parts = ln.strip().split(None, 1)
            if parts and parts[0].isdigit():
                pmap[int(parts[0])] = parts[1] if len(parts) > 1 else ""
    me = os.getpid()
    busy_tokens = ("msopprof", "full5_distribut", "a5_zerocopy_multi", "txr_hog_calib")
    busy_other_launcher = any(
        any(tok in a for tok in busy_tokens) and "WORKER_CHECK" not in a
        for pid, a in pmap.items() if pid != me
    )
    ka_pids = set()
    other_pids = set()
    for _, pid in rows:
        cmd = pmap.get(pid) or read_cmdline(pid)
        if TARGET in cmd:
            ka_pids.add(pid)
        else:
            other_pids.add(pid)
    print(json.dumps({
        "ok": True,
        "npu_proc_count": len(rows),
        "keepalive_pids": sorted(ka_pids),
        "other_npu_pids": sorted(other_pids),
        "busy_other_launcher": busy_other_launcher,
    }))

main()
"""

WORKER_STOP_KA_PY = r"""import json, os, signal, subprocess, time

TARGET = "/tmp/tilexr/l00826879/train_keepalive.py"

def find_target_pids():
    me = os.getpid()
    hits = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return hits
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == me:
            continue
        try:
            with open("/proc/" + name + "/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", errors="ignore").replace("\x00", " ")
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            continue
        if TARGET in cmd:
            hits.append(pid)
    return sorted(hits)

def count_npu_rows():
    npu = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if npu.returncode != 0:
        return -1
    in_proc = False
    cnt = 0
    for raw in npu.stdout.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            body = line.strip("|")
            if "No running processes" in body:
                continue
            toks = body.replace("|", " ").split()
            if len(toks) >= 3 and toks[0].isdigit() and toks[1].isdigit():
                cnt += 1
    return cnt

def main():
    stopped = set()
    initial = find_target_pids()
    for pid in initial:
        try:
            os.kill(pid, signal.SIGTERM)
            stopped.add(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            pass
    if initial:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not find_target_pids():
                break
            time.sleep(0.1)
        rem = find_target_pids()
        for pid in rem:
            try:
                os.kill(pid, signal.SIGKILL)
                stopped.add(pid)
            except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
                pass
        if rem:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if not find_target_pids():
                    break
                time.sleep(0.1)
    remaining_npu = count_npu_rows()
    if stopped and remaining_npu != 0:
        time.sleep(1.0)
        remaining_npu = count_npu_rows()
    print(json.dumps({
        "ok": True,
        "stopped_pids": sorted(stopped),
        "remaining_npu": remaining_npu,
    }))

main()
"""

CONTROLLER_PY = r"""import concurrent.futures, hashlib, json, os, re, shutil, subprocess, sys, time, uuid

job_name = CFG["job_name"]
verify_root = CFG["verify_root"]
local_tmp = CFG["local_tmp"]
result_path = CFG["result_path"]
prof_out_dir = CFG["prof_out_dir"]
node_launcher_py = CFG["node_launcher_py"]
worker_check_py = CFG["worker_check_py"]
worker_stop_ka_py = CFG["worker_stop_ka_py"]
cases = CFG["cases"]
cabA_pool = [2, 3, 6, 7, 5, 4, 0, 1]
cabB_pool = [15, 14, 13, 12, 11, 10, 9, 8]
shared_log_dir = os.path.dirname(result_path) + "/p3b_logs"

def run_worker_py(idx, script_src, timeout=20):
    if idx == 0:
        cmd = ["python3", "-"]
    else:
        host = job_name + "-worker-" + str(idx) + "." + job_name
        cmd = [
            "ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "root@" + host, "python3 -",
        ]
    try:
        p = subprocess.run(cmd, input=script_src, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return idx, {"ok": False, "error": type(exc).__name__}
    if p.returncode != 0:
        return idx, {"ok": False, "error": "rc_" + str(p.returncode)}
    lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return idx, {"ok": False, "error": "empty_stdout"}
    try:
        return idx, json.loads(lines[-1])
    except Exception as exc:
        return idx, {"ok": False, "error": "json_" + type(exc).__name__}

def check_worker(idx):
    return run_worker_py(idx, worker_check_py, timeout=20)

def stop_keepalive_on_workers(wlist):
    if not wlist:
        return {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wlist)) as ex:
        pairs = list(ex.map(lambda i: run_worker_py(i, worker_stop_ka_py, timeout=25), wlist))
    return {i: r for i, r in pairs}

poll_budget_s = 300.0
waited_s = 0.0
poll_attempts = 0
last_occ = {}
stopped_keepalive_total = {}
ip_cache = {}
held_cabA = []
held_cabB = []

def get_worker_ip(widx):
    if widx in ip_cache:
        return ip_cache[widx]
    if widx == 0:
        ip = subprocess.check_output(["bash", "-lc", "hostname -I | awk '{print $1}'"], text=True, timeout=15).strip()
    else:
        host = job_name + "-worker-" + str(widx) + "." + job_name
        ip = subprocess.check_output(
            ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "root@" + host, "hostname -I | awk '{print $1}'"],
            text=True,
            timeout=15,
        ).strip()
    ip_cache[widx] = ip
    return ip

def _clear_keepalive_list(wlist, checks_map):
    to_stop = [w for w in wlist if len((checks_map.get(w) or {}).get("keepalive_pids") or []) > 0]
    if not to_stop:
        return True
    stop_res = stop_keepalive_on_workers(to_stop)
    any_stopped = False
    ok_all = True
    for w in to_stop:
        sr = stop_res.get(w) or {"ok": False}
        spids = sr.get("stopped_pids") or []
        if spids:
            any_stopped = True
        wname = "worker-" + str(w)
        prev = stopped_keepalive_total.get(wname) or {"stopped": 0, "remaining_npu": 0}
        stopped_keepalive_total[wname] = {
            "stopped": prev["stopped"] + len(spids),
            "remaining_npu": sr.get("remaining_npu", -1),
        }
        if not sr.get("ok") or int(sr.get("remaining_npu", -1)) != 0:
            ok_all = False
    if any_stopped:
        time.sleep(1.0)
    return ok_all

def _is_eligible(info):
    if not info or not info.get("ok"):
        return False
    if info.get("busy_other_launcher") or info.get("other_npu_pids"):
        return False
    cnt = int(info.get("npu_proc_count", 0))
    return cnt == 0 or len(info.get("keepalive_pids") or []) > 0

def acquire_nodes(need_a, need_b):
    global waited_s, poll_attempts, last_occ, held_cabA, held_cabB
    if len(held_cabA) >= need_a and len(held_cabB) >= need_b:
        fast_a = held_cabA[:need_a]
        fast_b = held_cabB[:need_b]
        fast_list = fast_a + fast_b
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(fast_list)) as ex:
            fchecks = dict(ex.map(check_worker, fast_list))
        if all(_is_eligible(fchecks.get(w)) for w in fast_list):
            if _clear_keepalive_list(fast_list, fchecks):
                return fast_a, fast_b

    while True:
        poll_attempts += 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            checks = dict(ex.map(check_worker, cabA_pool + cabB_pool))
        occ = {}
        cabA_idle, cabA_ka = [], []
        cabB_idle, cabB_ka = [], []
        for idx in cabA_pool + cabB_pool:
            name = "worker-" + str(idx)
            info = checks.get(idx) or {"ok": False}
            if not info.get("ok"):
                occ[name] = -1
                continue
            if info.get("busy_other_launcher") or info.get("other_npu_pids"):
                occ[name] = -2
                continue
            cnt = int(info.get("npu_proc_count", 0))
            occ[name] = cnt
            ka_pids = info.get("keepalive_pids") or []
            is_a = idx in cabA_pool
            if cnt == 0:
                (cabA_idle if is_a else cabB_idle).append(idx)
            elif len(ka_pids) > 0:
                (cabA_ka if is_a else cabB_ka).append(idx)
        last_occ = occ
        candA = (cabA_idle + cabA_ka)[:max(need_a, 4)]
        candB = (cabB_idle + cabB_ka)[:max(need_b, 4)]
        if len(candA) >= need_a and len(candB) >= need_b:
            selA = candA[:need_a]
            selB = candB[:need_b]
            if _clear_keepalive_list(selA + selB, checks):
                held_cabA = candA
                held_cabB = candB
                return selA, selB
        remaining = poll_budget_s - waited_s
        if remaining <= 0:
            return None, None
        sleep_s = min(10.0, remaining)
        time.sleep(sleep_s)
        waited_s += sleep_s

os.makedirs(shared_log_dir, exist_ok=True)
if os.path.exists(prof_out_dir):
    shutil.rmtree(prof_out_dir)
os.makedirs(prof_out_dir, exist_ok=True)

mapping_path = os.path.join(verify_root, "pr297-on", "install", "share", "tilexr", "profiling", "tilexr_alltoall_a5.mapping.json")
with open(mapping_path, "r", encoding="utf-8") as mf:
    mapping_obj = json.load(mf)
a5_mapping_sha256 = hashlib.sha256(
    json.dumps(mapping_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
).hexdigest()

def kill_on_workers(wlist):
    def kill_one(idx):
        if idx == 0:
            subprocess.run(["bash", "-lc", "pkill -9 -f verify-20261229/ || true"], capture_output=True, timeout=10)
        else:
            host = job_name + "-worker-" + str(idx) + "." + job_name
            subprocess.run(
                ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "root@" + host, "pkill -9 -f verify-20261229/ || true"],
                capture_output=True,
                timeout=15,
            )
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wlist)) as ex:
        list(ex.map(kill_one, wlist))

def inspect_prof(prof_dir):
    from pathlib import Path
    prof_py = os.path.join(verify_root, "profiling-py")
    subprocess.run(["bash", "-lc", "ls -la '" + prof_dir + "' >/dev/null 2>&1 || true"], capture_output=True, timeout=10)
    capture_dirs = []
    for root, dirs, files in os.walk(prof_dir):
        if any(".manifest-" in fn and fn.endswith(".json") for fn in files):
            capture_dirs.append(root)
    capture_dirs = sorted(set(capture_dirs))
    if not capture_dirs:
        all_files = []
        for root, _, files in os.walk(prof_dir):
            for fn in files:
                all_files.append(os.path.relpath(os.path.join(root, fn), prof_dir))
        return {"ok": False, "capture_dirs": 0, "files": len(all_files), "sample": sorted(all_files)[:8]}

    checks = []
    all_ok = True
    sys.path.insert(0, prof_py)
    for cdir in capture_dirs:
        subprocess.run(["bash", "-lc", "ls -la '" + cdir + "' >/dev/null 2>&1 || true"], capture_output=True, timeout=10)
        files = sorted(os.listdir(cdir))
        shard_by_base = {}
        for fn in files:
            m = re.match(r"^(.+)\.manifest-(\d+)\.json$", fn)
            if m:
                base, rev = m.group(1), int(m.group(2))
                prev = shard_by_base.get(base)
                if prev is None or rev > prev[0]:
                    shard_by_base[base] = (rev, os.path.join(cdir, fn))
        shards = [v[1] for _, v in sorted(shard_by_base.items())]
        recs = sorted(os.path.join(cdir, fn) for fn in files if fn.endswith(".records.bin"))
        info = {"dir": os.path.basename(cdir), "shards": len(shards), "records": len(recs)}
        c_ok = len(shards) == 64 and len(recs) == 64
        s0 = None
        if shards:
            with open(shards[0], "r", encoding="utf-8") as sf:
                s0 = json.load(sf)
            info["lanes_attr"] = (s0.get("attributes") or {}).get("expected_logical_lane_count")
            info["participants"] = len(s0.get("participants") or [])
            c_ok = c_ok and info["lanes_attr"] == "48" and info["participants"] == 48
        if c_ok:
            try:
                import tilexr_profiling.manifest as tx_manifest
                import tilexr_profiling.pairing as tx_pairing
                tx_manifest.MAX_MANIFEST_BYTES = max(tx_manifest.MAX_MANIFEST_BYTES, 32 * 1024 * 1024)
                loaded_shards = []
                for sp in shards:
                    with open(sp, "r", encoding="utf-8") as sf:
                        loaded_shards.append(json.load(sf))
                expected = {
                    "schema": tx_manifest.MANIFEST_SCHEMA,
                    "attempt_id": s0["attempt_id"],
                    "capture_id": s0["capture_id"],
                    "mapping_sha256": s0["mapping_sha256"],
                    "participants": [
                        {"stream_id": (r << 16) | l, "rank": r, "logical_lane": l, "sampled": True}
                        for r in range(64) for l in range(48)
                    ],
                }
                merged = tx_manifest.merge_manifest_shards(expected, loaded_shards, Path(mapping_path))
                run = tx_pairing.load_profile_run(Path(mapping_path), [Path(r) for r in recs], manifest=merged)
                info["pairing_status"] = getattr(run, "status", None)
                info["expected_streams"] = getattr(run, "expected_stream_count", None)
                info["present_streams"] = getattr(run, "present_stream_count", None)
                info["usable_streams"] = getattr(run, "usable_stream_count", None)
                info["diagnostics"] = len(getattr(run, "diagnostics", None) or [])
                c_ok = (
                    c_ok
                    and info.get("pairing_status") == "complete"
                    and info.get("present_streams") == 3072
                    and info.get("diagnostics") == 0
                )
            except Exception as exc:
                info["pairing_note"] = (type(exc).__name__ + ": " + str(exc))[:180]
                c_ok = False
        info["ok"] = c_ok
        if not c_ok:
            all_ok = False
        checks.append(info)
    return {"ok": all_ok, "capture_count": len(capture_dirs), "captures": checks[:4]}

def run_case(idx, spec, wlist, rank0_ip):
    name = spec["name"]
    install_dir = os.path.join(verify_root, spec["tag"], "install")
    rank_size = len(wlist) * 8
    env_extra = dict(spec["env"])
    env_extra["TILEXR_COMM_ID"] = rank0_ip + ":" + str(29600 + idx * 10)
    is_prof = bool(spec.get("prof_rounds"))
    if is_prof:
        env_extra["TILEXR_ENABLE_PROFILING"] = "1"
        env_extra["TILEXR_PROFILING_OUTPUT_DIR"] = prof_out_dir
        env_extra["TILEXR_PROFILING_CAPTURE_ID"] = str(uuid.uuid4())
        env_extra["TILEXR_PROFILING_A5_MAPPING_SHA256"] = a5_mapping_sha256

    t0 = time.monotonic()
    def launch_node(pair):
        node_idx, widx = pair
        ncfg = {
            "install_dir": install_dir,
            "local_tmp": local_tmp,
            "node_idx": node_idx,
            "rank_size": rank_size,
            "case_name": name,
            "bytes": spec["bytes"],
            "warmup": spec["warmup"],
            "iters": spec["iters"],
            "sched": spec["sched"],
            "prof_rounds": spec.get("prof_rounds", ""),
            "env_extra": env_extra,
            "shared_log_dir": shared_log_dir,
        }
        py_src = "import json\nNCFG = json.loads(" + json.dumps(json.dumps(ncfg)) + ")\n" + node_launcher_py
        if widx == 0:
            p = subprocess.run(["python3", "-"], input=py_src, capture_output=True, text=True, timeout=140)
        else:
            host = job_name + "-worker-" + str(widx) + "." + job_name
            p = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "-p", "2222", "root@" + host, "python3 -"],
                input=py_src,
                capture_output=True,
                text=True,
                timeout=140,
            )
        return widx, p.returncode, (p.stderr or "")[-200:]

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wlist)) as ex:
        node_res = list(ex.map(launch_node, list(enumerate(wlist))))

    node_rcs = {str(widx): rc for widx, rc, _ in node_res}
    all_rc_ok = all(rc == 0 for _, rc, _ in node_res)
    if not all_rc_ok:
        kill_on_workers(wlist)

    subprocess.run(["ls", shared_log_dir], capture_output=True, timeout=10)
    r0_path = os.path.join(shared_log_dir, name + "_rank0.log")
    r0_text = ""
    if os.path.isfile(r0_path):
        with open(r0_path, "r", encoding="utf-8", errors="replace") as rf:
            r0_text = rf.read()
    metrics = []
    for ln in r0_text.splitlines():
        if any(k in ln for k in ("algbw", "busbw", "max_us", "fails=", "errs=")):
            metrics.append(ln.strip()[:260])
    fail_hits = re.findall(r"fails=([0-9]+)", r0_text)
    err_hits = re.findall(r"errs=([0-9]+)", r0_text)
    check_ok = (len(fail_hits) > 0 and all(int(x) == 0 for x in fail_hits) and all(int(x) == 0 for x in err_hits))
    entry = {
        "name": name,
        "sha": spec["sha"][:8],
        "ranks": rank_size,
        "workers": wlist,
        "ok": all_rc_ok and check_ok,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "node_rcs": node_rcs,
        "metrics": metrics[-6:],
    }
    if not entry["ok"]:
        entry["rank0_tail"] = r0_text.splitlines()[-8:]
        errs = {str(widx): err for widx, rc, err in node_res if rc != 0 and err}
        if errs:
            entry["node_errs"] = errs
    if is_prof and entry["ok"]:
        pinfo = inspect_prof(prof_out_dir)
        entry["profiling"] = pinfo
        entry["ok"] = entry["ok"] and pinfo["ok"]
    return entry

t_all = time.monotonic()
results = []
all_ok = True
wait_timeout = None
for idx, spec in enumerate(cases):
    need_a, need_b = (2, 2) if spec["topology"] == "32p_ab" else (4, 4)
    selA, selB = acquire_nodes(need_a, need_b)
    if selA is None:
        all_ok = False
        wait_timeout = {
            "case": spec["name"],
            "waited_s": round(waited_s, 1),
            "poll_attempts": poll_attempts,
            "last_occupancy": last_occ,
        }
        break
    wlist = selA + selB
    r0_ip = get_worker_ip(selA[0])
    res = run_case(idx, spec, wlist, r0_ip)
    results.append(res)
    if not res["ok"]:
        all_ok = False

report = {
    "ok": all_ok,
    "waited_s": round(waited_s, 1),
    "poll_attempts": poll_attempts,
    "stopped_keepalive": stopped_keepalive_total,
    "elapsed_s": round(time.monotonic() - t_all, 2),
    "cases": results,
}
if wait_timeout is not None:
    report["wait_timeout"] = wait_timeout
with open(result_path, "w", encoding="utf-8") as rf:
    json.dump(report, rf, ensure_ascii=False, indent=2)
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


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    gb = 1073741824
    cases = [
        {
            "name": "pr290_64p_il3_1g",
            "tag": "pr290-off",
            "sha": "fd946429e7aac143933b5fb29827b528667ddc5c",
            "topology": "64p_ab",
            "bytes": gb, "warmup": 2, "iters": 10, "sched": "0:0:0",
            "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "3", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "4", "TILEXR_A5_PRIMARY_1024": "765", "TILEXR_A5_SEND_WINDOW": "1"},
        },
        {
            "name": "pr294_32p_dd_1g",
            "tag": "pr294-off",
            "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a",
            "topology": "32p_ab",
            "bytes": gb, "warmup": 2, "iters": 10, "sched": "0:0:0,1850:0:1520",
            "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "1"},
        },
        {
            "name": "pr294_64p_dd_1g",
            "tag": "pr294-off",
            "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a",
            "topology": "64p_ab",
            "bytes": gb, "warmup": 2, "iters": 10, "sched": "860:860:780",
            "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "8", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "1"},
        },
        {
            "name": "pr297_64p_zc_bal64_1g",
            "tag": "pr297-off",
            "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44",
            "topology": "64p_ab",
            "bytes": gb, "warmup": 2, "iters": 10, "sched": "0:0:0,790:790:790",
            "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"},
        },
        {
            "name": "pr297_64p_zc_dd_1g",
            "tag": "pr297-off",
            "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44",
            "topology": "64p_ab",
            "bytes": gb, "warmup": 2, "iters": 10, "sched": "850:850:660",
            "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"},
        },
        {
            "name": "pr297_64p_zc_bal64_prof",
            "tag": "pr297-on",
            "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44",
            "topology": "64p_ab",
            "bytes": gb, "warmup": 1, "iters": 3, "sched": "795:795:795", "prof_rounds": "1,2,3",
            "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"},
        },
    ]
    cfg = {
        "job_name": JOB_NAME,
        "verify_root": VERIFY_ROOT,
        "local_tmp": LOCAL_TMP_ROOT,
        "result_path": RESULT_PATH,
        "prof_out_dir": PROF_OUT_DIR,
        "node_launcher_py": NODE_LAUNCHER_PY,
        "worker_check_py": WORKER_CHECK_PY,
        "worker_stop_ka_py": WORKER_STOP_KA_PY,
        "cases": cases,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + CONTROLLER_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=620)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "verify_remaining6", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
