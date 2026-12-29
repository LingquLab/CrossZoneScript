#!/usr/bin/env python3
"""Diagnose Batch 2 (pr290) 165s timeout on c5a942b9 and clean up only our verify-20261229/ processes."""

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
RUN_DIR = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/20261229_193714_{JOB_NAME}"
LOCAL_TMP_ROOT = f"/tmp/tilexr/{WIN_USER}/{JOB_NAME}"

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

WORKER_DIAG_PY = r"""import json, os, re, signal, subprocess, time

LOCAL_TMP = WCFG["local_tmp"]
IS_W0 = WCFG["is_w0"]
TARGET = "/mnt/sfsturbo/tilexr/workspaces/l00826879/repos/verify-20261229/"
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
NUM_RE = re.compile(r"\b\d+\b")

def clean_s(s, limit=160):
    t = str(s or "").replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub(" ", t).strip()[:limit]

def parse_npu_rows(text):
    in_proc = False
    pids = []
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
                pids.append(int(toks[1]))
    return pids

def snapshot_npu():
    p = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if p.returncode != 0:
        return -1, []
    pids = parse_npu_rows(p.stdout)
    ps = subprocess.run(["ps", "-eo", "pid=,comm=,args="], capture_output=True, text=True, timeout=10)
    pmap = {}
    if ps.returncode == 0:
        for raw in ps.stdout.splitlines():
            parts = raw.strip().split(None, 2)
            if len(parts) >= 2 and parts[0].isdigit():
                pmap[int(parts[0])] = (clean_s(parts[1], 32), clean_s(parts[2] if len(parts) > 2 else parts[1], 100))
    groups = {}
    for pid in sorted(set(pids)):
        comm, cmd = pmap.get(pid, ("", ""))
        key = (comm, NUM_RE.sub("<N>", cmd)[:80])
        ent = groups.get(key)
        if ent is None:
            groups[key] = {"cnt": 1, "comm": comm, "cmd": cmd}
        else:
            ent["cnt"] += 1
    return len(pids), sorted(groups.values(), key=lambda x: (-x["cnt"], x["comm"]))[:4]

def find_our_pids():
    me = os.getpid()
    hits = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return hits
    for nm in names:
        if not nm.isdigit():
            continue
        pid = int(nm)
        if pid == me:
            continue
        try:
            with open("/proc/" + nm + "/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", errors="ignore").replace("\x00", " ")
        except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
            continue
        if TARGET in cmd:
            hits.append(pid)
    return sorted(hits)

occ_before, groups_before = snapshot_npu()
stopped = set()
initial = find_our_pids()
for pid in initial:
    try:
        os.kill(pid, signal.SIGTERM)
        stopped.add(pid)
    except OSError:
        pass
if initial:
    dl = time.monotonic() + 2.0
    while time.monotonic() < dl:
        if not find_our_pids():
            break
        time.sleep(0.1)
    rem = find_our_pids()
    for pid in rem:
        try:
            os.kill(pid, signal.SIGKILL)
            stopped.add(pid)
        except OSError:
            pass
    if rem:
        time.sleep(1.0)
occ_after, _ = snapshot_npu()

out = {
    "ok": True,
    "occ_before": occ_before,
    "occ_after": occ_after,
    "stopped_ours": len(stopped),
    "npu_groups": groups_before,
}

if IS_W0:
    rt = os.path.join(LOCAL_TMP, "runtime_logs")
    logs = {}
    if os.path.isdir(rt):
        for dn in sorted(os.listdir(rt)):
            if not dn.startswith("c5a9_"):
                continue
            dpath = os.path.join(rt, dn)
            if not os.path.isdir(dpath):
                continue
            tail = []
            for fn in ("rank0.log", "rank1.log"):
                fp = os.path.join(dpath, fn)
                if os.path.isfile(fp):
                    with open(fp, "r", encoding="utf-8", errors="replace") as rf:
                        lines = [clean_s(ln, 200) for ln in rf.read().splitlines() if ln.strip()]
                    if lines:
                        tail = [fn + ": " + ln for ln in lines[-10:]]
                        break
            logs[dn] = tail
    out["w0_c5a9_logs"] = logs

print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
"""

CONTROLLER_PY = r"""import concurrent.futures, json, os, re, subprocess

job_name = CFG["job_name"]
run_dir = CFG["run_dir"]
local_tmp = CFG["local_tmp"]
worker_diag_py = CFG["worker_diag_py"]
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

def clean_s(s, limit=260):
    t = str(s or "").replace("\r\n", "\n").replace("\r", "\n")
    return CTRL_RE.sub(" ", t).strip()[:limit]

def run_one(idx):
    name = "worker-" + str(idx)
    wcfg = {"local_tmp": local_tmp, "is_w0": (idx == 0)}
    src = "import json\nWCFG = json.loads(" + json.dumps(json.dumps(wcfg)) + ")\n" + worker_diag_py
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
        p = subprocess.run(cmd, input=src, capture_output=True, text=True, timeout=25)
    except Exception as exc:
        return name, {"ok": False, "error": type(exc).__name__}
    if p.returncode != 0:
        return name, {"ok": False, "error": "rc_" + str(p.returncode)}
    lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return name, {"ok": False, "error": "empty_stdout"}
    try:
        return name, json.loads(lines[-1])
    except Exception as exc:
        return name, {"ok": False, "error": "json_" + type(exc).__name__}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    workers = dict(ex.map(run_one, range(8)))

log_dir = os.path.join(run_dir, "nodes", "worker-0", "results", "pr290_refresh_logs")
saved_clock = {}
if os.path.isdir(log_dir):
    subprocess.run(["ls", "-la", log_dir], capture_output=True, timeout=10)
    for fn in sorted(os.listdir(log_dir)):
        fp = os.path.join(log_dir, fn)
        if not os.path.isfile(fp):
            continue
        with open(fp, "r", encoding="utf-8", errors="replace") as rf:
            lines = [clean_s(ln, 260) for ln in rf.read().splitlines()]
        clocks = [ln for ln in lines if "CLOCK_RES" in ln]
        saved_clock[clean_s(fn, 80)] = clocks if clocks else lines[-4:]

out = {
    "ok": True,
    "saved_pr290_clock": saved_clock,
    "workers": workers,
}
raw = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
if len(raw.encode("utf-8")) > 13500:
    w0 = workers.get("worker-0") or {}
    if isinstance(w0.get("w0_c5a9_logs"), dict):
        items = sorted(w0["w0_c5a9_logs"].items())
        w0["w0_c5a9_logs"] = {k: v[-6:] for k, v in items[-6:]}
    raw = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
print("__MA_JSON__" + raw)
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
        "local_tmp": LOCAL_TMP_ROOT,
        "worker_diag_py": WORKER_DIAG_PY,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + CONTROLLER_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=60)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "diag_cleanup", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
