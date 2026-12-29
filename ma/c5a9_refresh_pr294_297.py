#!/usr/bin/env python3
"""Batch 3 on c5a942b9: PR #294 (c0806c15) and PR #297 (f1532754) 13-case optimal sweep."""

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
JOB_NAME = "ma-job-c5a942b9-51d9-4017-8118-46559b32e007"
RUNS_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs"
VERIFY_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261229"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
RESULT_FILENAME = "pr294_297_refresh.json"

JOB_TEXT = """作业ID
c5a942b9-51d9-4017-8118-46559b32e007
SSH 远程开发
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31116
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
8
计算节点信息
worker-0: 12.16.30.254
worker-1: 12.16.12.94
worker-2: 12.16.50.86
worker-3: 12.16.35.252
worker-4: 12.16.29.193
worker-5: 12.16.19.194
worker-6: 12.16.21.62
worker-7: 12.16.21.155
"""

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

WORKER_CHECK_PY = r"""import json, os, subprocess

TARGET = "/tmp/tilexr/l00826879/train_keepalive.py"
BUSY_TOKENS = ("deepep_combine", "msopprof", "full5_distribut", "a5_zerocopy_multi", "txr_hog_calib")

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
    busy_other_launcher = any(
        any(tok in a for tok in BUSY_TOKENS) and "WORKER_CHECK" not in a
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
env_extra = NCFG["env_extra"]
shared_log_dir = NCFG["shared_log_dir"]

env_dump = subprocess.check_output(
    ["bash", "-c", "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 && env -0"],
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

subprocess.run(["bash", "-c", "ls '" + install_dir + "/bin/a5_clock_multi' '" + install_dir + "/lib' >/dev/null"], check=True)
case_log_dir = os.path.join(local_tmp, "runtime_logs", "c5a9_" + case_name)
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
    procs.append(subprocess.Popen(cmd, env=base_env, stdout=fh, stderr=subprocess.STDOUT))

deadline = time.monotonic() + 110.0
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

CONTROLLER_PY = r"""import concurrent.futures, datetime, json, os, re, subprocess, time

job_name = CFG["job_name"]
runs_root = CFG["runs_root"]
verify_root = CFG["verify_root"]
local_tmp = CFG["local_tmp"]
result_filename = CFG["result_filename"]
base_port = CFG["base_port"]
node_launcher_py = CFG["node_launcher_py"]
worker_check_py = CFG["worker_check_py"]
worker_stop_ka_py = CFG["worker_stop_ka_py"]
cases = CFG["cases"]

os.makedirs(runs_root, exist_ok=True)
existing = sorted(
    d for d in os.listdir(runs_root)
    if d.endswith("_" + job_name) and os.path.isdir(os.path.join(runs_root, d))
)
if existing:
    run_basename = existing[-1]
else:
    raw_ts = os.environ.get("MA_JOB_START_TIME") or "1798544234"
    try:
        ts_int = int(raw_ts)
    except ValueError:
        ts_int = 1798544234
    tz8 = datetime.timezone(datetime.timedelta(hours=8))
    stamp = datetime.datetime.fromtimestamp(ts_int, tz=tz8).strftime("%Y%m%d_%H%M%S")
    run_basename = stamp + "_" + job_name

run_dir = os.path.join(runs_root, run_basename)
os.makedirs(os.path.join(run_dir, "summary"), exist_ok=True)
for i in range(8):
    os.makedirs(os.path.join(run_dir, "nodes", "worker-" + str(i), "logs"), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "nodes", "worker-" + str(i), "results"), exist_ok=True)
result_path = os.path.join(run_dir, "nodes", "worker-0", "results", result_filename)
shared_log_dir = os.path.join(run_dir, "nodes", "worker-0", "results", result_filename.replace(".json", "_logs"))
os.makedirs(shared_log_dir, exist_ok=True)

def run_worker_py(idx, script_src, timeout=25):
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

def kill_on_workers(wlist):
    def kill_one(idx):
        cmd_str = "pkill -9 -f verify-20261229/ || true"
        if idx == 0:
            subprocess.run(["bash", "-lc", cmd_str], capture_output=True, timeout=10)
        else:
            host = job_name + "-worker-" + str(idx) + "." + job_name
            subprocess.run(
                ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                 "root@" + host, cmd_str],
                capture_output=True, timeout=15,
            )
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wlist)) as ex:
        list(ex.map(kill_one, wlist))

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    checks = dict(ex.map(lambda i: run_worker_py(i, worker_check_py, 20), range(8)))

occ = {}
busy = {}
ka_workers = []
for idx in range(8):
    wname = "worker-" + str(idx)
    info = checks.get(idx) or {"ok": False}
    if not info.get("ok"):
        occ[wname] = -1
        busy[wname] = "check_failed"
    elif info.get("busy_other_launcher") or info.get("other_npu_pids"):
        occ[wname] = int(info.get("npu_proc_count", -2))
        busy[wname] = "non_keepalive_busy"
    else:
        cnt = int(info.get("npu_proc_count", 0))
        occ[wname] = cnt
        if len(info.get("keepalive_pids") or []) > 0:
            ka_workers.append(idx)

if busy:
    print("__MA_JSON__" + json.dumps({
        "ok": False,
        "error": "workers_busy",
        "occupancy": occ,
        "busy": busy,
    }, ensure_ascii=False))
    raise SystemExit(0)

stopped_summary = {}
if ka_workers:
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ka_workers)) as ex:
        stop_res = dict(ex.map(lambda i: run_worker_py(i, worker_stop_ka_py, 25), ka_workers))
    bad = {}
    any_stopped = False
    for w in ka_workers:
        sr = stop_res.get(w) or {"ok": False}
        spids = sr.get("stopped_pids") or []
        if spids:
            any_stopped = True
        stopped_summary["worker-" + str(w)] = {"stopped": len(spids), "remaining_npu": sr.get("remaining_npu", -1)}
        if not sr.get("ok") or int(sr.get("remaining_npu", -1)) != 0:
            bad["worker-" + str(w)] = sr
    if any_stopped:
        time.sleep(1.0)
    if bad:
        print("__MA_JSON__" + json.dumps({
            "ok": False,
            "error": "post_stop_not_idle",
            "not_idle": bad,
        }, ensure_ascii=False))
        raise SystemExit(0)

ip_tokens = subprocess.check_output(["hostname", "-I"], text=True, timeout=15).strip().split()
rank0_ip = next((t for t in ip_tokens if re.match(r"^\d+\.\d+\.\d+\.\d+$", t)), "")
if not rank0_ip:
    print("__MA_JSON__" + json.dumps({"ok": False, "error": "invalid_rank0_ip", "raw": ip_tokens[:4]}, ensure_ascii=False))
    raise SystemExit(0)

def run_case(idx, spec):
    name = spec["name"]
    install_dir = os.path.join(verify_root, spec["tag"], "install")
    wlist = spec["workers"]
    rank_size = len(wlist) * 8
    env_extra = dict(spec["env"])
    env_extra["TILEXR_COMM_ID"] = rank0_ip + ":" + str(base_port + idx * 10)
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
            "env_extra": env_extra,
            "shared_log_dir": shared_log_dir,
        }
        py_src = "import json\nNCFG = json.loads(" + json.dumps(json.dumps(ncfg)) + ")\n" + node_launcher_py
        try:
            if widx == 0:
                p = subprocess.run(["python3", "-"], input=py_src, capture_output=True, text=True, timeout=165)
            else:
                host = job_name + "-worker-" + str(widx) + "." + job_name
                p = subprocess.run(
                    ["ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
                     "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                     "root@" + host, "python3 -"],
                    input=py_src, capture_output=True, text=True, timeout=165,
                )
            return widx, p.returncode, (p.stderr or "")[-200:]
        except subprocess.TimeoutExpired:
            return widx, -124, "launch_timeout"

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
    metrics = [ln.strip()[:260] for ln in r0_text.splitlines() if "CLOCK_RES" in ln]
    fail_hits = re.findall(r"fails=([0-9]+)", r0_text)
    err_hits = re.findall(r"errs=([0-9]+)", r0_text)
    check_ok = (
        len(fail_hits) > 0
        and len(err_hits) > 0
        and all(int(x) == 0 for x in fail_hits)
        and all(int(x) == 0 for x in err_hits)
    )
    entry = {
        "name": name,
        "sha": spec["sha"][:8],
        "ranks": rank_size,
        "workers": wlist,
        "ok": all_rc_ok and check_ok,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "node_rcs": node_rcs,
        "metrics": metrics[-8:],
    }
    if not entry["ok"]:
        entry["rank0_tail"] = r0_text.splitlines()[-8:]
    return entry

t_all = time.monotonic()
results = []
all_ok = True
for idx, spec in enumerate(cases):
    res = run_case(idx, spec)
    results.append(res)
    if not res["ok"]:
        all_ok = False
        if idx == 0:
            break

report = {
    "ok": all_ok,
    "run_dir": run_dir,
    "rank0_ip": rank0_ip,
    "occupancy": occ,
    "stopped_keepalive": stopped_summary,
    "elapsed_s": round(time.monotonic() - t_all, 2),
    "cases": results,
}
with open(result_path, "w", encoding="utf-8") as rf:
    json.dump(report, rf, ensure_ascii=False, indent=2)
print("__MA_JSON__" + json.dumps(report, ensure_ascii=False, separators=(",", ":")))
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

    mb = 1024 * 1024
    cases = [
        {"name": "pr294_64p_128m", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 128 * mb, "warmup": 2, "iters": 12, "sched": "125:125:92", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "2", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr294_64p_256m", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 256 * mb, "warmup": 2, "iters": 12, "sched": "235:235:178", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "2", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr294_64p_512m", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 512 * mb, "warmup": 2, "iters": 12, "sched": "445:445:355", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "4", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr294_64p_1g", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 1024 * mb, "warmup": 2, "iters": 12, "sched": "0:0:0,845:845:770,860:860:780", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "8", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr294_32p_128m", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 4, 5], "bytes": 128 * mb, "warmup": 2, "iters": 12, "sched": "225:0:190", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "2", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr294_32p_1g", "tag": "pr294-off", "sha": "c0806c15ca35e71b221f212611772fd0590e7e6a", "workers": [0, 1, 4, 5], "bytes": 1024 * mb, "warmup": 2, "iters": 12, "sched": "0:0:0,1850:0:1520", "env": {"TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "4", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr297_64p_bal64_128m", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 128 * mb, "warmup": 2, "iters": 12, "sched": "104:104:104", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"}},
        {"name": "pr297_64p_bal64_256m", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 256 * mb, "warmup": 2, "iters": 12, "sched": "202:202:202", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"}},
        {"name": "pr297_64p_bal64_512m", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 512 * mb, "warmup": 2, "iters": 12, "sched": "400:400:400", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"}},
        {"name": "pr297_64p_bal64_1g", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 1024 * mb, "warmup": 2, "iters": 12, "sched": "0:0:0,775:775:775,780:780:780,785:785:785,790:790:790", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "5", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"}},
        {"name": "pr297_64p_dd_1g", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 1024 * mb, "warmup": 2, "iters": 12, "sched": "850:850:660", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "2"}},
        {"name": "pr297_64p_credit_128m", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 128 * mb, "warmup": 2, "iters": 12, "sched": "0:0:0", "env": {"TILEXR_A5_ZERO_COPY": "1", "TILEXR_A5_NO_CREDIT": "0", "TILEXR_A5_OVERLAP_COPY": "0", "TILEXR_A5_SDMA_OPT": "0", "TILEXR_A5_SDMA_CHUNKS": "1", "TILEXR_A5_INTERLEAVE": "0", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "1"}},
        {"name": "pr297_64p_wssd_dd_1g", "tag": "pr297-off", "sha": "f1532754038ca44b167349ee58a44a9fb1bd5d44", "workers": [0, 1, 2, 3, 4, 5, 6, 7], "bytes": 1024 * mb, "warmup": 2, "iters": 12, "sched": "845:845:770", "env": {"TILEXR_A5_ZERO_COPY": "0", "TILEXR_A5_NO_CREDIT": "1", "TILEXR_A5_OVERLAP_COPY": "1", "TILEXR_A5_SDMA_OPT": "2", "TILEXR_A5_SDMA_CHUNKS": "8", "TILEXR_A5_INTERLEAVE": "4", "TILEXR_A5_PRIMARY_1024": "768", "TILEXR_A5_SEND_WINDOW": "1"}},
    ]
    cfg = {
        "job_name": JOB_NAME,
        "runs_root": RUNS_ROOT,
        "verify_root": VERIFY_ROOT,
        "local_tmp": LOCAL_TMP_ROOT,
        "result_filename": RESULT_FILENAME,
        "base_port": 29850,
        "node_launcher_py": NODE_LAUNCHER_PY,
        "worker_check_py": WORKER_CHECK_PY,
        "worker_stop_ka_py": WORKER_STOP_KA_PY,
        "cases": cases,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + CONTROLLER_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=500)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "refresh_pr294_297", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
