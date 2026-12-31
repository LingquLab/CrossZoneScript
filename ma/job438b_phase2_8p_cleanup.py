#!/usr/bin/env python3
"""Phase 2 (Chassis 15): verify cleanup branch 3de025ca on 8P (12 perf/prof cases + check_status_8p)."""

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
JOB_ID = "438bc214-cfc9-4924-9c12-4203719058b2"
JOB_NAME = f"ma-job-{JOB_ID}"
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261231_143900_{JOB_NAME}"
VERIFY_ROOT = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261231"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
TARGET_SHA = "3de025ca2d9454b179f4e063d1998d1560c454bd"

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

WORKER_PY = r"""import hashlib, json, os, re, shutil, subprocess, time, uuid

install_off = CFG["install_off"]
install_on = CFG["install_on"]
local_tmp = CFG["local_tmp"]
result_path = CFG["result_path"]
worker_name = CFG["worker_name"]
target_sha = CFG["target_sha"]

def parse_npu_busy(text):
    in_proc = False
    cnt = 0
    for raw in text.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            if "No running processes" in line:
                continue
            toks = [t.strip() for t in line.strip("|").split("|")]
            if len(toks) >= 3 and re.search(r"\d", toks[0]) and toks[1].isdigit():
                cnt += 1
    return cnt

smi = subprocess.run(["timeout", "8", "npu-smi", "info"], capture_output=True, text=True, timeout=15)
busy = parse_npu_busy(smi.stdout)
if busy != 0:
    print("__MA_JSON__" + json.dumps({"ok": False, "error": worker_name + " busy npu_proc_count=" + str(busy)}))
    raise SystemExit(0)

for p in (install_off, install_on):
    subprocess.run(["bash", "-lc", "ls '" + p + "/bin' '" + p + "/lib' >/dev/null"], check=True)

prof_root = os.path.join(local_tmp, "prof_cleanup8p")
if os.path.exists(prof_root):
    shutil.rmtree(prof_root)
os.makedirs(prof_root, exist_ok=True)
os.makedirs(os.path.join(local_tmp, "runtime_logs"), exist_ok=True)
os.makedirs(os.path.join(local_tmp, "jit_cache"), exist_ok=True)
os.makedirs(os.path.join(local_tmp, "pycache"), exist_ok=True)
os.makedirs(os.path.dirname(result_path), exist_ok=True)

mapping_path = os.path.join(install_on, "share", "tilexr", "profiling", "tilexr_collectives_coarse.mapping.json")
with open(mapping_path, "r", encoding="utf-8") as mf:
    mapping_obj = json.load(mf)
mapping_sha256 = hashlib.sha256(
    json.dumps(mapping_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
).hexdigest()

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
base_env["TILEXR_ENABLE_SDMA"] = "1"
base_env["TILEXR_ENABLE_CREDIT_IPC"] = "1"

cases = [
    ("fullmesh8_21qp_128m", install_off, "urma_fullmesh8", 21, 134217728, 5, 20, None, None),
    ("fullmesh8_21qp_256m", install_off, "urma_fullmesh8", 21, 268435456, 5, 20, None, None),
    ("fullmesh8_21qp_1g", install_off, "urma_fullmesh8", 21, 1073741824, 5, 20, None, None),
    ("clos8_21qp_128m", install_off, "urma_fullmesh_clos8", 21, 134217728, 5, 20, None, None),
    ("clos8_21qp_256m", install_off, "urma_fullmesh_clos8", 21, 268435456, 5, 20, None, None),
    ("clos8_21qp_1g", install_off, "urma_fullmesh_clos8", 21, 1073741824, 5, 20, None, None),
    ("clos8_21qp_256m_200iter", install_off, "urma_fullmesh_clos8", 21, 268435456, 5, 200, None, None),
    ("fullmesh8_39qp_1g", install_off, "urma_fullmesh8", 39, 1073741824, 5, 10, None, None),
    ("clos8_39qp_1g", install_off, "urma_fullmesh_clos8", 39, 1073741824, 5, 10, None, None),
    ("grouped8_39qp_256m", install_off, None, 39, 268435456, 3, 10, None, None),
    ("prof_fullmesh8_21qp_256m", install_on, "urma_fullmesh8", 21, 268435456, 1, 2, os.path.join(prof_root, "fullmesh8"), 15),
    ("prof_clos8_21qp_256m", install_on, "urma_fullmesh_clos8", 21, 268435456, 1, 2, os.path.join(prof_root, "clos8"), 29),
]

def run_case(idx, spec):
    name, install_dir, variant, qp, nbytes, warmup, iters, prof_dir, expected_lanes = spec
    t0 = time.monotonic()
    perf_bin = os.path.join(install_dir, "bin", "tilexr_collective_perf")
    env = dict(base_env)
    env["LD_LIBRARY_PATH"] = os.path.join(install_dir, "lib") + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    env["TILEXR_COMM_ID"] = "127.0.0.1:" + str(29200 + idx * 10)
    env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(qp)
    env.pop("TILEXR_KERNEL_VARIANT", None)
    if variant is not None:
        env["TILEXR_KERNEL_VARIANT"] = variant
    for k in ("TILEXR_ENABLE_PROFILING", "TILEXR_PROFILING_OUTPUT_DIR", "TILEXR_PROFILING_CAPTURE_ID", "TILEXR_PROFILING_COARSE_MAPPING_SHA256"):
        env.pop(k, None)
    if prof_dir is not None:
        os.makedirs(prof_dir, exist_ok=True)
        env["TILEXR_ENABLE_PROFILING"] = "1"
        env["TILEXR_PROFILING_OUTPUT_DIR"] = prof_dir
        env["TILEXR_PROFILING_CAPTURE_ID"] = str(uuid.uuid4())
        env["TILEXR_PROFILING_COARSE_MAPPING_SHA256"] = mapping_sha256

    case_log_dir = os.path.join(local_tmp, "runtime_logs", "c8p_" + name)
    if os.path.exists(case_log_dir):
        shutil.rmtree(case_log_dir)
    os.makedirs(case_log_dir, exist_ok=True)

    procs = []
    fhs = []
    for r in range(8):
        fh = open(os.path.join(case_log_dir, "rank" + str(r) + ".log"), "w", encoding="utf-8")
        fhs.append(fh)
        cmd = [
            perf_bin,
            "--op", "alltoall",
            "--datatype", "int32",
            "--rank-size", "8",
            "--rank", str(r),
            "--first-npu", "0",
            "--comm-mode", "shared-qp",
            "--comm-domain", "0",
            "--min-bytes", str(nbytes),
            "--max-bytes", str(nbytes),
            "--step-factor", "2",
            "--warmup-iters", str(warmup),
            "--iters", str(iters),
            "--check", "1",
        ]
        procs.append(subprocess.Popen(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT))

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
        time.sleep(0.2)
    rcs = []
    for p in procs:
        try:
            rcs.append(p.wait(timeout=5))
        except subprocess.TimeoutExpired:
            p.kill()
            rcs.append(-9)
    for fh in fhs:
        fh.close()

    with open(os.path.join(case_log_dir, "rank0.log"), "r", encoding="utf-8", errors="replace") as rf:
        r0_text = rf.read()
    row = None
    for ln in r0_text.splitlines():
        pts = ln.split()
        if len(pts) >= 12 and pts[0] == "alltoall" and pts[1] == "int32" and pts[2] == "8":
            row = {
                "bytes": int(pts[3]),
                "count": int(pts[4]),
                "iters": int(pts[5]),
                "algbw_gbs": float(pts[6]),
                "busbw_gbs": float(pts[7]),
                "avg_us": float(pts[8]),
                "min_us": pts[9],
                "max_us": pts[10],
                "errors": int(pts[11]),
            }
    ok = (not timed_out) and all(rc == 0 for rc in rcs) and (row is not None) and (row["errors"] == 0)
    entry = {
        "name": name,
        "ok": ok,
        "timed_out": timed_out,
        "rcs": rcs,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "row": row,
    }
    if not ok:
        entry["rank0_tail"] = r0_text.splitlines()[-10:]
    if ok and prof_dir is not None:
        all_files = []
        for root, _, files in os.walk(prof_dir):
            for fn in files:
                all_files.append(os.path.join(root, fn))
        shards = sorted(f for f in all_files if ".manifest-" in os.path.basename(f) and f.endswith(".json"))
        rec_files = sorted(f for f in all_files if f.endswith(".bin") or ".records" in os.path.basename(f))
        if not rec_files:
            rec_files = sorted(f for f in all_files if not f.endswith(".json"))
        prof_check = {
            "record_files": len(rec_files),
            "manifest_shards": len(shards),
            "expected_lanes": expected_lanes,
        }
        shard_ok = len(shards) >= 8 and len(rec_files) >= 8
        if shards:
            rank0_shard = next((s for s in shards if "rank0" in os.path.basename(s) or "_r0_" in os.path.basename(s) or "-r0" in os.path.basename(s)), shards[0])
            with open(rank0_shard, "r", encoding="utf-8") as sf:
                sobj = json.load(sf)
            attrs = sobj.get("attributes") or {}
            vers = sobj.get("versions") or {}
            stages = ((sobj.get("execution") or {}).get("stages")) or []
            lanes_val = attrs.get("expected_logical_lane_count")
            kver_val = vers.get("kernel_version")
            backend_val = stages[0].get("backend") if stages else None
            part_count = len(sobj.get("participants") or [])
            prof_check.update({
                "lanes_attr": lanes_val,
                "participants": part_count,
                "kernel_version": kver_val,
                "backend": backend_val,
            })
            shard_ok = shard_ok and (lanes_val == str(expected_lanes)) and (kver_val == "aiv_coarse_markers.v1") and (backend_val == "UDMA+SDMA") and (part_count == expected_lanes)
        prof_check["ok"] = shard_ok
        entry["profiling"] = prof_check
        entry["ok"] = entry["ok"] and shard_ok
    return entry

def run_check_status_case():
    t0 = time.monotonic()
    chk_bin = os.path.join(install_off, "bin", "check_status_8p")
    env = dict(base_env)
    env["LD_LIBRARY_PATH"] = os.path.join(install_off, "lib") + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    env["TILEXR_COMM_ID"] = "127.0.0.1:29350"
    env["TILEXR_UDMA_SHARED_QP_COUNT"] = "21"
    env["TILEXR_KERNEL_VARIANT"] = "urma_fullmesh8"
    case_log_dir = os.path.join(local_tmp, "runtime_logs", "c8p_check_status_8p")
    if os.path.exists(case_log_dir):
        shutil.rmtree(case_log_dir)
    os.makedirs(case_log_dir, exist_ok=True)
    procs = []
    fhs = []
    for r in range(8):
        fh = open(os.path.join(case_log_dir, "rank" + str(r) + ".log"), "w", encoding="utf-8")
        fhs.append(fh)
        procs.append(subprocess.Popen([chk_bin, "--rank", str(r), "--device-id", str(r)], env=env, stdout=fh, stderr=subprocess.STDOUT))
    deadline = time.monotonic() + 90.0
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
        time.sleep(0.2)
    rcs = []
    for p in procs:
        try:
            rcs.append(p.wait(timeout=5))
        except subprocess.TimeoutExpired:
            p.kill()
            rcs.append(-9)
    for fh in fhs:
        fh.close()
    ok_markers = 0
    r0_tail = []
    for r in range(8):
        txt = open(os.path.join(case_log_dir, "rank" + str(r) + ".log"), "r", encoding="utf-8", errors="replace").read()
        if "CHECK_STATUS_8P_OK" in txt:
            ok_markers += 1
        if r == 0:
            r0_tail = txt.splitlines()[-10:]
    ok = (not timed_out) and all(rc == 0 for rc in rcs) and ok_markers == 8
    ent = {"name": "check_status_8p_21qp", "ok": ok, "timed_out": timed_out, "rcs": rcs, "ok_markers": ok_markers, "elapsed_s": round(time.monotonic() - t0, 2)}
    if not ok:
        ent["rank0_tail"] = r0_tail
    return ent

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
if all_ok or len(results) == len(cases):
    chk = run_check_status_case()
    results.append(chk)
    if not chk["ok"]:
        all_ok = False

report = {
    "ok": all_ok,
    "commit": target_sha,
    "worker": worker_name,
    "chassis": 15,
    "mapping_sha256": mapping_sha256,
    "elapsed_s": round(time.monotonic() - t_all, 2),
    "cases": results,
}
with open(result_path, "w", encoding="utf-8") as rf:
    json.dump(report, rf, ensure_ascii=False, indent=2)
print("__MA_JSON__" + json.dumps(report, ensure_ascii=False))
"""

DISPATCH_PY = r"""import concurrent.futures, json, re, subprocess

job_name = CFG["job_name"]
install_off = CFG["install_off"]
install_on = CFG["install_on"]
local_tmp = CFG["local_tmp"]
run_dir = CFG["run_dir"]
target_sha = CFG["target_sha"]
worker_py = CFG["worker_py"]
candidates = [3, 7, 4, 6, 5, 2, 1]

def parse_npu_busy(text):
    in_proc = False
    cnt = 0
    for raw in text.splitlines():
        line = raw.strip()
        if "Process id" in line:
            in_proc = True
            continue
        if in_proc and line.startswith("|") and not line.startswith("|=") and not line.startswith("+"):
            if "No running processes" in line:
                continue
            toks = [t.strip() for t in line.strip("|").split("|")]
            if len(toks) >= 3 and re.search(r"\d", toks[0]) and toks[1].isdigit():
                cnt += 1
    return cnt

def check_worker(idx):
    name = "worker-" + str(idx)
    host = job_name + "-worker-" + str(idx) + "." + job_name
    try:
        p = subprocess.run(
            ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
             "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-o", "LogLevel=ERROR", "root@" + host, "timeout 8 npu-smi info"],
            capture_output=True, text=True, timeout=16,
        )
    except Exception:
        return idx, name, -1
    if p.returncode != 0:
        return idx, name, -1
    return idx, name, parse_npu_busy(p.stdout)

with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
    checks = list(ex.map(check_worker, candidates))

occupancy = {name: cnt for _, name, cnt in checks}
idle_set = {idx for idx, _, cnt in checks if cnt == 0}
chosen_idx = next((i for i in candidates if i in idle_set), None)
if chosen_idx is None:
    print("__MA_JSON__" + json.dumps({"ok": False, "error": "no_idle_worker_in_chassis15", "occupancy": occupancy}, ensure_ascii=False))
    raise SystemExit(0)

chosen_name = "worker-" + str(chosen_idx)
result_path = run_dir + "/nodes/" + chosen_name + "/results/cleanup8p_8p_verify.json"
wcfg = {
    "install_off": install_off,
    "install_on": install_on,
    "local_tmp": local_tmp,
    "result_path": result_path,
    "worker_name": chosen_name,
    "target_sha": target_sha,
}
inner_py = "import json\nCFG = json.loads(" + json.dumps(json.dumps(wcfg)) + ")\n" + worker_py
host = job_name + "-" + chosen_name + "." + job_name
proc = subprocess.run(
    ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
     "-o", "LogLevel=ERROR", "-p", "2222", "root@" + host, "python3 -"],
    input=inner_py,
    capture_output=True,
    text=True,
    timeout=390,
)

lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("__MA_JSON__")]
if not lines:
    print("__MA_JSON__" + json.dumps({"ok": False, "chosen": chosen_name, "occupancy": occupancy, "rc": proc.returncode, "stderr": proc.stderr[-500:]}, ensure_ascii=False))
else:
    obj = json.loads(lines[-1][len("__MA_JSON__"):])
    obj["occupancy"] = occupancy
    print("__MA_JSON__" + json.dumps(obj, ensure_ascii=False))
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

    dcfg = {
        "job_name": JOB_NAME,
        "install_off": f"{VERIFY_ROOT}/cleanup8p-off/install",
        "install_on": f"{VERIFY_ROOT}/cleanup8p-on/install",
        "local_tmp": LOCAL_TMP_ROOT,
        "run_dir": RUN_DIR,
        "target_sha": TARGET_SHA,
        "worker_py": WORKER_PY,
    }
    outer_py = f"import json\nCFG = json.loads({json.dumps(json.dumps(dcfg))})\n" + DISPATCH_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, outer_py, timeout=410)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "verify_8p_cleanup", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
