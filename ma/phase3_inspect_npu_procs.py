#!/usr/bin/env python3
"""Read-only probe: inspect NPU processes and launcher chains on worker-0..15."""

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
JOB_NAME = "ma-job-a9d147ce-9c23-4b7c-b9de-6c8f9058cc22"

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

WORKER_PROBE_PY = r"""import json, os, re, subprocess

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
FLAG_SECRET_RE = re.compile(
    r"(--(?:token|password|passwd|secret|api[-_]?key|access[-_]?key|secret[-_]?key|ak|sk)(?:=|\s+))(\S+)",
    re.IGNORECASE,
)
KV_SECRET_RE = re.compile(
    r"(\b(?:token|password|passwd|secret|api[-_]?key|access[-_]?key|secret[-_]?key|ak|sk)=)(\S+)",
    re.IGNORECASE,
)
URL_CRED_RE = re.compile(r"(://)([^/\s:@]+):([^/\s@]+)(@)")
KW_RE = re.compile(
    r"(train|pretrain|finetune|torchrun|msrun|deepspeed|mindspeed|megatron|full5|clock|a5_clock|ray|mpirun|pdsh|ascend)",
    re.IGNORECASE,
)
EXCLUDE_RE = re.compile(r"\b(sleep|sshd|jupyter|jupyterlab)\b", re.IGNORECASE)

def clean(text, limit=200):
    s = str(text or "")
    s = URL_CRED_RE.sub(r"\1***:***\4", s)
    s = FLAG_SECRET_RE.sub(r"\1<redacted>", s)
    s = KV_SECRET_RE.sub(r"\1<redacted>", s)
    s = CTRL_RE.sub(" ", s).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]

def get_cwd(pid):
    try:
        return clean(os.readlink("/proc/" + str(pid) + "/cwd"), 160)
    except Exception:
        return ""

def parse_npu_procs(text):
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
            toks = body.split()
            if len(toks) >= 3 and any(t.isdigit() for t in toks[:2]):
                npu_id = toks[0]
                pid = None
                pid_idx = -1
                for i in range(1, min(len(toks), 4)):
                    if toks[i].isdigit():
                        pid = int(toks[i])
                        pid_idx = i
                        break
                if pid is None:
                    for i in range(len(toks)):
                        if toks[i].isdigit():
                            pid = int(toks[i])
                            pid_idx = i
                            break
                proc_name = ""
                mem = ""
                if pid is not None:
                    rest = toks[pid_idx + 1:]
                    if len(rest) >= 2:
                        mem = rest[-1]
                        proc_name = " ".join(rest[:-1])
                    elif rest:
                        proc_name = rest[0]
                rows.append({
                    "npu_id": clean(npu_id, 16),
                    "pid": pid,
                    "proc_name": clean(proc_name, 80),
                    "mem": clean(mem, 32),
                })
    return rows

def parse_ps():
    p = subprocess.run(
        ["ps", "-eo", "pid=,ppid=,pgid=,user=,etime=,comm=,args="],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if p.returncode != 0:
        return {}, clean(p.stderr, 200)
    procs = {}
    for raw in p.stdout.splitlines():
        parts = raw.strip().split(None, 6)
        if len(parts) < 6:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            pgid = int(parts[2])
        except ValueError:
            continue
        user = clean(parts[3], 40)
        etime = clean(parts[4], 32)
        comm = clean(parts[5], 64)
        args = clean(parts[6] if len(parts) > 6 else parts[5], 200)
        procs[pid] = {
            "pid": pid,
            "ppid": ppid,
            "pgid": pgid,
            "user": user,
            "etime": etime,
            "comm": comm,
            "cmdline": args,
        }
    return procs, ""

def get_ancestors(pid, pmap):
    out = []
    seen = set()
    cur = pmap.get(pid)
    if not cur:
        return out
    ppid = cur["ppid"]
    for _ in range(4):
        if ppid <= 1 or ppid in seen:
            break
        seen.add(ppid)
        par = pmap.get(ppid)
        if not par:
            break
        out.append({
            "pid": par["pid"],
            "ppid": par["ppid"],
            "pgid": par["pgid"],
            "comm": par["comm"],
            "cmdline": par["cmdline"][:140],
        })
        ppid = par["ppid"]
    return out

def main():
    npu_res = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if npu_res.returncode != 0:
        print(json.dumps({
            "ok": False,
            "error": "npu_smi_failed",
            "rc": npu_res.returncode,
            "stderr": clean(npu_res.stderr, 200),
        }, ensure_ascii=False))
        return
    rows = parse_npu_procs(npu_res.stdout)
    pmap, ps_err = parse_ps()
    my_pid = os.getpid()

    by_pid = {}
    for row in rows:
        pid = row["pid"]
        if pid is None:
            continue
        ent = by_pid.setdefault(pid, {"npus": [], "proc_name": row["proc_name"], "mems": []})
        if row["npu_id"] not in ent["npus"]:
            ent["npus"].append(row["npu_id"])
        if row["mem"]:
            ent["mems"].append(row["mem"])

    groups = {}
    for pid in sorted(by_pid):
        info = by_pid[pid]
        p = pmap.get(pid)
        comm = p["comm"] if p else ""
        cmdline = p["cmdline"] if p else ""
        ppid = p["ppid"] if p else -1
        pgid = p["pgid"] if p else -1
        user = p["user"] if p else ""
        etime = p["etime"] if p else ""
        cwd = get_cwd(pid)
        key = (info["proc_name"], comm, cmdline[:120], ppid)
        g = groups.get(key)
        if g is None:
            g = {
                "count": 0,
                "npus": [],
                "pids": [],
                "pgids": [],
                "user": user,
                "etime": etime,
                "cwd": cwd,
                "proc_name": info["proc_name"],
                "comm": comm,
                "cmdline": cmdline[:200],
                "ancestors": get_ancestors(pid, pmap),
            }
            groups[key] = g
        g["count"] += 1
        for n in info["npus"]:
            if n not in g["npus"] and len(g["npus"]) < 16:
                g["npus"].append(n)
        if len(g["pids"]) < 16:
            g["pids"].append(pid)
        if pgid >= 0 and pgid not in g["pgids"] and len(g["pgids"]) < 8:
            g["pgids"].append(pgid)

    launchers = []
    seen_l = set()
    for pid in sorted(pmap):
        if pid == my_pid or pid in by_pid:
            continue
        p = pmap[pid]
        if p["cmdline"].startswith("python3 -"):
            continue
        if EXCLUDE_RE.search(p["comm"]) or EXCLUDE_RE.search(p["cmdline"]):
            continue
        if KW_RE.search(p["comm"]) or KW_RE.search(p["cmdline"]):
            lkey = (p["comm"], p["cmdline"][:120], p["ppid"])
            if lkey in seen_l:
                continue
            seen_l.add(lkey)
            launchers.append({
                "pid": p["pid"],
                "ppid": p["ppid"],
                "pgid": p["pgid"],
                "user": p["user"],
                "etime": p["etime"],
                "comm": p["comm"],
                "cwd": get_cwd(pid),
                "cmdline": p["cmdline"][:200],
            })
            if len(launchers) >= 6:
                break

    out = {
        "ok": True,
        "npu_proc_count": len(rows),
        "unique_pids": len(by_pid),
        "npu_groups": list(groups.values())[:8],
        "notable_launchers": launchers,
    }
    if ps_err:
        out["ps_err"] = ps_err
    print(json.dumps(out, ensure_ascii=False))

main()
"""

CONTROLLER_PY = r"""import concurrent.futures, json, subprocess

job_name = CFG["job_name"]
worker_probe_py = CFG["worker_probe_py"]

def probe_one(idx):
    name = "worker-" + str(idx)
    if idx == 0:
        cmd = ["python3", "-"]
    else:
        host = job_name + "-worker-" + str(idx) + "." + job_name
        cmd = [
            "ssh", "-p", "2222",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "root@" + host,
            "python3 -",
        ]
    try:
        p = subprocess.run(cmd, input=worker_probe_py, capture_output=True, text=True, timeout=20)
    except Exception as exc:
        return idx, {"ok": False, "error": type(exc).__name__}
    if p.returncode != 0:
        return idx, {"ok": False, "error": "rc_" + str(p.returncode), "stderr": (p.stderr or "").strip()[:160]}
    lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return idx, {"ok": False, "error": "empty_stdout"}
    try:
        return idx, json.loads(lines[-1])
    except Exception as exc:
        return idx, {"ok": False, "error": "json_" + type(exc).__name__}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    results = dict(ex.map(probe_one, range(16)))

occ = {}
busy_details = {}
errors = {}
for idx in range(16):
    name = "worker-" + str(idx)
    r = results.get(idx) or {"ok": False, "error": "missing"}
    if not r.get("ok"):
        occ[name] = -1
        errors[name] = r
        continue
    cnt = int(r.get("npu_proc_count", 0))
    occ[name] = cnt
    if cnt > 0 or r.get("notable_launchers"):
        busy_details[name] = {
            "npu_proc_count": cnt,
            "unique_pids": r.get("unique_pids", 0),
            "npu_groups": r.get("npu_groups", []),
            "notable_launchers": r.get("notable_launchers", []),
        }

cabA_idle = [i for i in range(0, 8) if occ.get("worker-" + str(i)) == 0]
cabB_idle = [i for i in range(8, 16) if occ.get("worker-" + str(i)) == 0]

report = {
    "ok": True,
    "occupancy": occ,
    "cabA_idle": cabA_idle,
    "cabB_idle": cabB_idle,
    "busy_details": busy_details,
}
if errors:
    report["errors"] = errors

encoded = json.dumps(report, ensure_ascii=False)
if len(encoded.encode("utf-8")) > 15500:
    sig_map = {}
    for wname, detail in busy_details.items():
        gsig = [
            (g.get("proc_name"), g.get("comm"), (g.get("cmdline") or "")[:120],
             [(a.get("comm"), (a.get("cmdline") or "")[:100]) for a in (g.get("ancestors") or [])])
            for g in (detail.get("npu_groups") or [])
        ]
        lsig = [
            (l.get("comm"), (l.get("cmdline") or "")[:120])
            for l in (detail.get("notable_launchers") or [])
        ]
        key = json.dumps({"g": gsig, "l": lsig, "c": detail.get("npu_proc_count")}, ensure_ascii=False, sort_keys=True)
        ent = sig_map.get(key)
        if ent is None:
            sig_map[key] = {
                "workers": [wname],
                "sample_worker": wname,
                "npu_proc_count": detail.get("npu_proc_count"),
                "npu_groups": detail.get("npu_groups", []),
                "notable_launchers": detail.get("notable_launchers", []),
            }
        else:
            ent["workers"].append(wname)
    report = {
        "ok": True,
        "occupancy": occ,
        "cabA_idle": cabA_idle,
        "cabB_idle": cabB_idle,
        "collapsed": True,
        "busy_signatures": list(sig_map.values()),
    }
    if errors:
        report["errors"] = errors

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
        "worker_probe_py": WORKER_PROBE_PY,
    }
    script = f"import json\nCFG = json.loads({json.dumps(json.dumps(cfg))})\n" + CONTROLLER_PY
    try:
        res = modelarts_workers.run_entry_python(parsed["entry"], key_file, script, timeout=55)
    except Exception as exc:
        return _emit_err({"ok": False, "stage": "inspect_npu_procs", "error": f"{type(exc).__name__}: {_clean(exc, 400, key_file)}"})

    if not res.get("ok"):
        return _emit_err(res)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
