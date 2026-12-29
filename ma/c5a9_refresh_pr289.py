#!/usr/bin/env python3
"""Batch 1 on c5a942b9: init hybrid workspace and run full 16-case PR #289 (8b28176d) optimal sweep."""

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
PR289_SHA = "8b28176d2b12b733ac76128990a09d0fd28cb413"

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

WORKER_BENCH_PY = r"""import json, os, shutil, subprocess, time

install_off = WCFG["install_off"]
local_tmp = WCFG["local_tmp"]
result_path = WCFG["result_path"]
worker_name = WCFG["worker_name"]
cases = WCFG["cases"]

for sub in ("runtime_logs", "jit_cache", "pycache"):
    os.makedirs(os.path.join(local_tmp, sub), exist_ok=True)
os.makedirs(os.path.dirname(result_path), exist_ok=True)
subprocess.run(["bash", "-lc", "ls '" + install_off + "/bin' '" + install_off + "/lib' >/dev/null"], check=True)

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
base_env["LD_LIBRARY_PATH"] = os.path.join(install_off, "lib") + (":" + base_env["LD_LIBRARY_PATH"] if base_env.get("LD_LIBRARY_PATH") else "")
base_env["TILEXR_ENABLE_SDMA"] = "1"
base_env["TILEXR_ENABLE_CREDIT_IPC"] = "1"

perf_bin = os.path.join(install_off, "bin", "tilexr_collective_perf")

def run_case(idx, spec):
    name = spec["name"]
    t0 = time.monotonic()
    env = dict(base_env)
    env["TILEXR_COMM_ID"] = "127.0.0.1:" + str(29200 + idx * 10)
    env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(spec["qp"])
    env["TILEXR_KERNEL_VARIANT"] = spec["variant"]
    case_log_dir = os.path.join(local_tmp, "runtime_logs", "pr289r_" + name)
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
            "--min-bytes", str(spec["bytes"]),
            "--max-bytes", str(spec["bytes"]),
            "--step-factor", "2",
            "--warmup-iters", str(spec["warmup"]),
            "--iters", str(spec["iters"]),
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

payload = {
    "ok": all_ok,
    "worker": worker_name,
    "elapsed_s": round(time.monotonic() - t_all, 2),
    "cases": results,
}
with open(result_path, "w", encoding="utf-8") as rf:
    json.dump(payload, rf, ensure_ascii=False, indent=2)
print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
"""

CONTROLLER_PY = r"""import concurrent.futures, datetime, json, os, subprocess, time

job_name = CFG["job_name"]
runs_root = CFG["runs_root"]
verify_root = CFG["verify_root"]
local_tmp = CFG["local_tmp"]
pr289_sha = CFG["pr289_sha"]
worker_bench_py = CFG["worker_bench_py"]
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

meta_path = os.path.join(run_dir, "job_meta.json")
if not os.path.isfile(meta_path):
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump({"job_name": job_name, "run_dir": run_dir, "created_at": int(time.time())}, mf, indent=2)

latest_link = os.path.join(runs_root, "latest")
tmp_link = os.path.join(runs_root, ".latest." + str(os.getpid()))
if os.path.lexists(tmp_link):
    os.unlink(tmp_link)
os.symlink(run_basename, tmp_link)
os.replace(tmp_link, latest_link)

def parse_npu_rows(text):
    in_proc = False
    cnt = 0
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
                cnt += 1
    return cnt

def prep_worker(idx):
    name = "worker-" + str(idx)
    cmd_str = (
        "mkdir -p '" + local_tmp + "/runtime_logs' '" + local_tmp + "/jit_cache' '" + local_tmp + "/pycache' && "
        "ls '" + verify_root + "' >/dev/null && npu-smi info"
    )
    if idx == 0:
        p = subprocess.run(["bash", "-lc", cmd_str], capture_output=True, text=True, timeout=20)
    else:
        host = job_name + "-worker-" + str(idx) + "." + job_name
        p = subprocess.run(
            ["ssh", "-n", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
             "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "root@" + host, cmd_str],
            capture_output=True, text=True, timeout=25,
        )
    if p.returncode != 0:
        return name, -1
    return name, parse_npu_rows(p.stdout)

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    occ = dict(ex.map(prep_worker, range(8)))

order = [1, 2, 3, 4, 5, 6, 7, 0]
sel_idx = None
for i in order:
    if occ.get("worker-" + str(i)) == 0:
        sel_idx = i
        break

if sel_idx is None:
    print("__MA_JSON__" + json.dumps({"ok": False, "error": "no_idle_worker", "occupancy": occ}, ensure_ascii=False))
    raise SystemExit(0)

sel_name = "worker-" + str(sel_idx)
result_path = os.path.join(run_dir, "nodes", sel_name, "results", "pr289_refresh.json")
wcfg = {
    "install_off": os.path.join(verify_root, "pr289-off", "install"),
    "local_tmp": local_tmp,
    "result_path": result_path,
    "worker_name": sel_name,
    "cases": cases,
}
wsrc = "import json\nWCFG = json.loads(" + json.dumps(json.dumps(wcfg)) + ")\n" + worker_bench_py
if sel_idx == 0:
    p = subprocess.run(["python3", "-"], input=wsrc, capture_output=True, text=True, timeout=390)
else:
    host = job_name + "-worker-" + str(sel_idx) + "." + job_name
    p = subprocess.run(
        ["ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
         "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
         "root@" + host, "python3 -"],
        input=wsrc, capture_output=True, text=True, timeout=390,
    )

if p.returncode != 0:
    print("__MA_JSON__" + json.dumps({
        "ok": False,
        "error": "worker_rc_" + str(p.returncode),
        "worker": sel_name,
        "stderr": (p.stderr or "").strip()[:300],
    }, ensure_ascii=False))
    raise SystemExit(0)

lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
res = json.loads(lines[-1])
out = {
    "ok": bool(res.get("ok")),
    "run_dir": run_dir,
    "commit": pr289_sha,
    "worker": sel_name,
    "occupancy": occ,
    "elapsed_s": res.get("elapsed_s"),
    "cases": res.get("cases"),
}
print("__MA_JSON__" + json.dumps(out, ensure_ascii=False, separators=(",", ":")))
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
        {"name": "fullmesh8_21qp_32m", "variant": "urma_fullmesh8", "qp": 21, "bytes": 32 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_21qp_64m", "variant": "urma_fullmesh8", "qp": 21, "bytes": 64 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_21qp_128m", "variant": "urma_fullmesh8", "qp": 21, "bytes": 128 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_21qp_256m", "variant": "urma_fullmesh8", "qp": 21, "bytes": 256 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_21qp_512m", "variant": "urma_fullmesh8", "qp": 21, "bytes": 512 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_21qp_1g", "variant": "urma_fullmesh8", "qp": 21, "bytes": 1024 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_32m", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 32 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_64m", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 64 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_128m", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 128 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_256m", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 256 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_512m", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 512 * mb, "warmup": 5, "iters": 50},
        {"name": "clos8_21qp_1g", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 1024 * mb, "warmup": 5, "iters": 50},
        {"name": "fullmesh8_39qp_1g", "variant": "urma_fullmesh8", "qp": 39, "bytes": 1024 * mb, "warmup": 5, "iters": 20},
        {"name": "clos8_39qp_1g", "variant": "urma_fullmesh_clos8", "qp": 39, "bytes": 1024 * mb, "warmup": 5, "iters": 20},
        {"name": "clos8_21qp_256m_1000iter", "variant": "urma_fullmesh_clos8", "qp": 21, "bytes": 256 * mb, "warmup": 5, "iters": 1000},
        {"name": "fullmesh8_21qp_256m_1000iter", "variant": "urma_fullmesh8", "qp": 21, "bytes": 256 * mb, "warmup": 5, "iters": 1000},
    ]

    cfg = {
        "job_name": JOB_NAME,
        "runs_root": RUNS_ROOT,
        "verify_root": VERIFY_ROOT,
        "local_tmp": LOCAL_TMP_ROOT,
        "pr289_sha": PR289_SHA,
        "worker_bench_py": WORKER_BENCH_PY,
        "cases": cases,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + CONTROLLER_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=420)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "refresh_pr289", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
