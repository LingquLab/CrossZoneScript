#!/usr/bin/env python3
"""Phase 2 (Chassis 5): 16P AllToAll two scenarios (cross-half [10,13] vs same-half [10,15]) x 1GB/4GB."""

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
CLEANUP_OFF = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261231/cleanup8p-off/install"
PR290_OFF = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261229/pr290-off/install"
PR290_BENCH = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/verify-20261231/pr290-bench/bench_alltoall_16p"
LOCAL_TMP = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"
RANK0_IP = "4.30.108.23"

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

NODE_RUNNER_PY = r"""import json, os, re, shutil, subprocess, time

bin_path = NCFG["bin_path"]
lib_dir = NCFG["lib_dir"]
local_tmp = NCFG["local_tmp"]
node_idx = NCFG["node_idx"]
rank_size = NCFG["rank_size"]
case_name = NCFG["case_name"]
kind = NCFG["kind"]
nbytes = NCFG["bytes"]
warmup = NCFG["warmup"]
iters = NCFG["iters"]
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
for k, v in env_extra.items():
    base_env[k] = str(v)

case_log_dir = os.path.join(local_tmp, "runtime_logs", "p2_16p_" + case_name)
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
    ]
    if kind == "clock":
        cmd.extend(["--schedules", "0:0:0"])
    procs.append(subprocess.Popen(cmd, env=base_env, stdout=fh, stderr=subprocess.STDOUT))

deadline = time.monotonic() + 180.0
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

bench_rows = []
clock_lines = []
rank0_tail = []
for r_local in range(8):
    grank = node_idx * 8 + r_local
    lpath = os.path.join(case_log_dir, "rank" + str(grank) + ".log")
    txt = open(lpath, "r", encoding="utf-8", errors="replace").read()
    if grank == 0:
        rank0_tail = txt.splitlines()[-10:]
        shutil.copy2(lpath, os.path.join(shared_log_dir, "rank0.log"))
    for ln in txt.splitlines():
        if ln.startswith("BENCH_RES "):
            kv = {}
            for tok in ln.split()[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
            bench_rows.append(kv)
        elif grank == 0 and "CLOCK_RES " in ln:
            clock_lines.append(ln.strip()[:220])
    if rcs[r_local] != 0:
        shutil.copy2(lpath, os.path.join(shared_log_dir, "rank" + str(grank) + ".log"))

print("__NODE_JSON__" + json.dumps({
    "node_idx": node_idx,
    "rcs": rcs,
    "timed_out": timed_out,
    "bench_rows": bench_rows,
    "clock_lines": clock_lines,
    "rank0_tail": rank0_tail,
}, ensure_ascii=False))
"""

ORCH_PY = r"""import concurrent.futures, json, os, re, subprocess, time

job_name = CFG["job_name"]
run_dir = CFG["run_dir"]
local_tmp = CFG["local_tmp"]
cleanup_off = CFG["cleanup_off"]
pr290_off = CFG["pr290_off"]
pr290_bench = CFG["pr290_bench"]
rank0_ip = CFG["rank0_ip"]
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

def ssh_exec(idx, cmd, timeout=30, stdin_text=None):
    ssh_cmd = [
        "ssh", "-p", "2222", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "LogLevel=ERROR", "root@" + host_of(idx), cmd,
    ]
    if stdin_text is None:
        ssh_cmd.insert(1, "-n")
    return subprocess.run(ssh_cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout)

def check_and_refresh(idx):
    p = ssh_exec(idx, "timeout 8 npu-smi info", timeout=20)
    if p.returncode != 0:
        return idx, -1
    cnt = parse_npu(p.stdout)
    refresh = (
        f"ls '{cleanup_off}/bin' '{cleanup_off}/lib' '{pr290_off}/bin' '{pr290_off}/lib' "
        f"'{os.path.dirname(pr290_bench)}' >/dev/null"
    )
    ssh_exec(idx, refresh, timeout=20)
    return idx, cnt

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
    checks = dict(ex.map(check_and_refresh, [10, 13, 15]))

occ = {f"worker-{k}": v for k, v in sorted(checks.items())}
if any(v != 0 for v in checks.values()):
    print("__MA_JSON__" + json.dumps({"ok": False, "error": "target_workers_not_idle", "occupancy": occ}, ensure_ascii=False))
    raise SystemExit(0)

gb1 = 1073741824
gb4 = 4294967296
pr290_env = {
    "TILEXR_A5_NO_CREDIT": "1",
    "TILEXR_A5_OVERLAP_COPY": "1",
    "TILEXR_A5_INTERLEAVE": "0",
    "TILEXR_A5_SDMA_OPT": "2",
    "TILEXR_A5_SDMA_CHUNKS": "8",
    "TILEXR_A5_SEND_WINDOW": "1",
}

cases = [
    ("main_cross_half_1g", [10, 13], "bench", os.path.join(cleanup_off, "bin", "bench_alltoall_16p"), os.path.join(cleanup_off, "lib"), gb1, 3, 10, {}),
    ("main_cross_half_4g", [10, 13], "bench", os.path.join(cleanup_off, "bin", "bench_alltoall_16p"), os.path.join(cleanup_off, "lib"), gb4, 3, 10, {}),
    ("main_same_half_1g", [10, 15], "bench", os.path.join(cleanup_off, "bin", "bench_alltoall_16p"), os.path.join(cleanup_off, "lib"), gb1, 3, 10, {}),
    ("main_same_half_4g", [10, 15], "bench", os.path.join(cleanup_off, "bin", "bench_alltoall_16p"), os.path.join(cleanup_off, "lib"), gb4, 3, 10, {}),
    ("pr290_cross_half_1g", [10, 13], "bench", pr290_bench, os.path.join(pr290_off, "lib"), gb1, 3, 10, pr290_env),
    ("pr290_cross_half_4g", [10, 13], "bench", pr290_bench, os.path.join(pr290_off, "lib"), gb4, 3, 10, pr290_env),
    ("pr290_same_half_1g", [10, 15], "bench", pr290_bench, os.path.join(pr290_off, "lib"), gb1, 3, 10, pr290_env),
    ("pr290_same_half_4g", [10, 15], "bench", pr290_bench, os.path.join(pr290_off, "lib"), gb4, 3, 10, pr290_env),
    ("pr290_clock_cross_half_1g", [10, 13], "clock", os.path.join(pr290_off, "bin", "a5_clock_multi"), os.path.join(pr290_off, "lib"), gb1, 2, 10, pr290_env),
    ("pr290_clock_cross_half_4g", [10, 13], "clock", os.path.join(pr290_off, "bin", "a5_clock_multi"), os.path.join(pr290_off, "lib"), gb4, 2, 10, pr290_env),
    ("pr290_clock_same_half_1g", [10, 15], "clock", os.path.join(pr290_off, "bin", "a5_clock_multi"), os.path.join(pr290_off, "lib"), gb1, 2, 10, pr290_env),
    ("pr290_clock_same_half_4g", [10, 15], "clock", os.path.join(pr290_off, "bin", "a5_clock_multi"), os.path.join(pr290_off, "lib"), gb4, 2, 10, pr290_env),
]

def run_node(node_idx, widx, spec, port):
    name, _, kind, bin_path, lib_dir, nbytes, warmup, iters, extra = spec
    env_extra = dict(extra)
    env_extra["TILEXR_COMM_ID"] = rank0_ip + ":" + str(port)
    shared_log_dir = os.path.join(run_dir, "nodes", "worker-" + str(widx), "logs", "p2_16p_" + name)
    ncfg = {
        "bin_path": bin_path,
        "lib_dir": lib_dir,
        "local_tmp": local_tmp,
        "node_idx": node_idx,
        "rank_size": 16,
        "case_name": name,
        "kind": kind,
        "bytes": nbytes,
        "warmup": warmup,
        "iters": iters,
        "env_extra": env_extra,
        "shared_log_dir": shared_log_dir,
    }
    script = "import json\nNCFG = json.loads(" + json.dumps(json.dumps(ncfg)) + ")\n" + node_runner
    try:
        p = ssh_exec(widx, "python3 -", timeout=200, stdin_text=script)
    except subprocess.TimeoutExpired:
        return {"node_idx": node_idx, "worker": widx, "ok": False, "err": "ssh_timeout_200s"}
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("__NODE_JSON__")]
    if not lines:
        return {"node_idx": node_idx, "worker": widx, "ok": False, "rc": p.returncode, "err": (p.stderr or "")[-240:]}
    obj = json.loads(lines[-1][len("__NODE_JSON__"):])
    obj["worker"] = widx
    obj["ok"] = (not obj.get("timed_out")) and all(r == 0 for r in obj.get("rcs", []))
    return obj

t_all = time.monotonic()
results = []
all_ok = True
for idx, spec in enumerate(cases):
    name, wlist, kind, _, _, nbytes, warmup, iters, _ = spec
    port = 29400 + idx * 10
    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(run_node, ni, wi, spec, port) for ni, wi in enumerate(wlist)]
        nres = sorted([f.result() for f in futs], key=lambda x: x["node_idx"])
    elapsed = round(time.monotonic() - t0, 2)
    nodes_ok = all(r.get("ok") for r in nres)
    rec = {
        "name": name,
        "workers": wlist,
        "kind": kind,
        "bytes": nbytes,
        "elapsed_s": elapsed,
        "node_rcs": {str(r["worker"]): r.get("rcs", r.get("err")) for r in nres},
    }
    if kind == "bench":
        rows = []
        for r in nres:
            rows.extend(r.get("bench_rows") or [])
        total_errors = sum(int(x.get("errors", 1)) for x in rows) if rows else -1
        if len(rows) == 16:
            algbws = [float(x["algbw"]) for x in rows]
            avgs = [float(x["avg_us"]) for x in rows]
            mins = [float(x["min_us"]) for x in rows]
            maxs = [float(x["max_us"]) for x in rows]
            algbw_worst = min(algbws)
            rec.update({
                "rank_count": len(rows),
                "total_errors": total_errors,
                "algbw_worst": round(algbw_worst, 3),
                "algbw_mean": round(sum(algbws) / len(algbws), 3),
                "busbw_worst": round(algbw_worst * 15.0 / 16.0, 3),
                "avg_us_max": round(max(avgs), 1),
                "min_us_min": round(min(mins), 1),
                "max_us_max": round(max(maxs), 1),
            })
        else:
            rec.update({"rank_count": len(rows), "total_errors": total_errors})
        ok = nodes_ok and len(rows) == 16 and total_errors == 0
    else:
        clines = []
        for r in nres:
            if r["node_idx"] == 0:
                clines = r.get("clock_lines") or []
        clock_ok = bool(clines) and all(("fails=0" in l and "errs=0" in l) for l in clines)
        rec["clock_lines"] = clines
        ok = nodes_ok and clock_ok
    rec["ok"] = ok
    if not ok:
        all_ok = False
        r0 = next((r for r in nres if r["node_idx"] == 0), {})
        rec["rank0_tail"] = (r0.get("rank0_tail") or [])[-10:]
    results.append(rec)
    time.sleep(1.0)

summary_path = os.path.join(run_dir, "summary", "16p_two_scenarios_1g_4g.json")
os.makedirs(os.path.dirname(summary_path), exist_ok=True)
report = {
    "ok": all_ok,
    "chassis": 5,
    "scenarios": {
        "cross_half": {"workers": [10, 13], "server_index": [40, 44]},
        "same_half": {"workers": [10, 15], "server_index": [40, 41]},
    },
    "rank0_ip": rank0_ip,
    "occupancy": occ,
    "elapsed_s": round(time.monotonic() - t_all, 2),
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


def main() -> int:
    parsed = modelarts_workers.parse_job_text(JOB_TEXT)
    key_file = _find_key(parsed.get("key_pair") or "")
    if key_file is None:
        return _emit_err({"ok": False, "stage": "find_key", "error": "private_key_not_found"})

    cfg = {
        "job_name": JOB_NAME,
        "run_dir": RUN_DIR,
        "local_tmp": LOCAL_TMP,
        "cleanup_off": CLEANUP_OFF,
        "pr290_off": PR290_OFF,
        "pr290_bench": PR290_BENCH,
        "rank0_ip": RANK0_IP,
        "node_runner": NODE_RUNNER_PY,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + ORCH_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=520)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "p2_16p_bench", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        compact = {
            "ok": False,
            "summary_path": res.get("summary_path"),
            "error": res.get("error"),
            "occupancy": res.get("occupancy"),
            "statuses": [
                {
                    "name": c.get("name"),
                    "ok": c.get("ok"),
                    "algbw_worst": c.get("algbw_worst"),
                    "errs": c.get("total_errors"),
                    "tail": (c.get("rank0_tail") or [])[-3:] if not c.get("ok") else [],
                }
                for c in (res.get("cases") or [])
            ],
        }
        return _emit_err(compact)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
