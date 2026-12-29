#!/usr/bin/env python3
"""Compact read-only probe: inspect NPU processes and launchers on worker-0..15 (<= 6000 bytes)."""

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
    r"(train|pretrain|finetune|torchrun|msrun|deepspeed|mindspeed|megatron|full5|clock|a5_clock|msopprof|calib|ray|mpirun|pdsh|bisheng|tar)",
    re.IGNORECASE,
)
EXCLUDE_RE = re.compile(r"\b(sleep|sshd|jupyter|jupyterlab|ma-training-toolkit)\b", re.IGNORECASE)
NUM_RE = re.compile(r"\b\d+\b")

def clean(text, limit=120):
    s = str(text or "")
    s = URL_CRED_RE.sub(r"\1***:***\4", s)
    s = FLAG_SECRET_RE.sub(r"\1<redacted>", s)
    s = KV_SECRET_RE.sub(r"\1<redacted>", s)
    s = CTRL_RE.sub(" ", s).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]

def norm_key(cmd):
    return NUM_RE.sub("<N>", cmd or "")[:120]

def get_cwd(pid):
    try:
        return clean(os.readlink("/proc/" + str(pid) + "/cwd"), 60)
    except Exception:
        return ""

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

def parse_ps():
    p = subprocess.run(
        ["ps", "-eo", "pid=,ppid=,user=,etime=,comm=,args="],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if p.returncode != 0:
        return {}
    procs = {}
    for raw in p.stdout.splitlines():
        parts = raw.strip().split(None, 5)
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        user = clean(parts[2], 24)
        etime = clean(parts[3], 16)
        comm = clean(parts[4], 32)
        args = clean(parts[5] if len(parts) > 5 else parts[4], 160)
        procs[pid] = {
            "pid": pid,
            "ppid": ppid,
            "user": user,
            "etime": etime,
            "comm": comm,
            "cmdline": args,
        }
    return procs

def main():
    npu_res = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15)
    if npu_res.returncode != 0:
        print(json.dumps({"ok": False, "error": "npu_smi_rc_" + str(npu_res.returncode)}))
        return
    rows = parse_npu_rows(npu_res.stdout)
    pmap = parse_ps()
    my_pid = os.getpid()
    unique_pids = sorted({pid for _, pid in rows})

    groups = {}
    for pid in unique_pids:
        p = pmap.get(pid)
        comm = p["comm"] if p else ""
        cmd = (p["cmdline"] if p else "")[:100]
        etime = (p["etime"] if p else "")[:16]
        cwd = get_cwd(pid)
        ppid = p["ppid"] if p else -1
        par = pmap.get(ppid) if ppid > 1 else None
        par_comm = (par["comm"] if par else "")[:32]
        par_cmd = (par["cmdline"] if par else "")[:80]
        gkey = (comm, norm_key(cmd), par_comm, norm_key(par_cmd))
        ent = groups.get(gkey)
        if ent is None:
            groups[gkey] = {
                "cnt": 1,
                "comm": comm,
                "cmd": cmd,
                "cwd": cwd,
                "etime": etime,
                "par": par_comm,
                "par_cmd": par_cmd,
            }
        else:
            ent["cnt"] += 1

    npu_groups = sorted(groups.values(), key=lambda x: (-x["cnt"], x["comm"]))[:4]

    lnch = []
    seen_l = set()
    pid_set = set(unique_pids)
    for pid in sorted(pmap):
        if pid <= 1 or pid == my_pid or pid in pid_set:
            continue
        p = pmap[pid]
        if p["cmdline"].startswith("python3 -"):
            continue
        if EXCLUDE_RE.search(p["comm"]) or EXCLUDE_RE.search(p["cmdline"]):
            continue
        if KW_RE.search(p["comm"]) or KW_RE.search(p["cmdline"]):
            lk = (p["comm"], norm_key(p["cmdline"]))
            if lk in seen_l:
                continue
            seen_l.add(lk)
            lnch.append({
                "comm": p["comm"][:32],
                "etime": p["etime"][:16],
                "cmd": p["cmdline"][:100],
            })
            if len(lnch) >= 3:
                break

    print(json.dumps({
        "ok": True,
        "occ": len(rows),
        "npu": npu_groups,
        "lnch": lnch,
    }, ensure_ascii=False))

main()
"""

CONTROLLER_PY = r"""import concurrent.futures, json, re, subprocess

job_name = CFG["job_name"]
worker_probe_py = CFG["worker_probe_py"]
NUM_RE = re.compile(r"\b\d+\b")

def nkey(s):
    return NUM_RE.sub("<N>", str(s or ""))

def probe_one(idx):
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
        return idx, {"ok": False, "error": "rc_" + str(p.returncode)}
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
errors = {}
sig_map = {}
for idx in range(16):
    name = "worker-" + str(idx)
    r = results.get(idx) or {"ok": False, "error": "missing"}
    if not r.get("ok"):
        occ[name] = -1
        errors[name] = r.get("error", "err")
        continue
    cnt = int(r.get("occ", 0))
    occ[name] = cnt
    npu = r.get("npu") or []
    lnch = r.get("lnch") or []
    if cnt == 0 and not lnch:
        continue
    nsig = [(g.get("cnt"), g.get("comm"), nkey(g.get("cmd")), g.get("par"), nkey(g.get("par_cmd"))) for g in npu]
    lsig = [(l.get("comm"), nkey(l.get("cmd"))) for l in lnch]
    skey = json.dumps([cnt, nsig, lsig], ensure_ascii=False, sort_keys=True)
    ent = sig_map.get(skey)
    if ent is None:
        sig_map[skey] = {
            "workers": [name],
            "occ": cnt,
            "npu": npu,
            "lnch": lnch,
        }
    else:
        ent["workers"].append(name)

groups = list(sig_map.values())
cabA_idle = [i for i in range(0, 8) if occ.get("worker-" + str(i)) == 0]
cabB_idle = [i for i in range(8, 16) if occ.get("worker-" + str(i)) == 0]

report = {
    "ok": True,
    "occupancy": occ,
    "cabA_idle": cabA_idle,
    "cabB_idle": cabB_idle,
    "groups": groups,
}
if errors:
    report["errors"] = errors

raw = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
if len(raw.encode("utf-8")) > 6000:
    slim = []
    for g in groups[:12]:
        slim_npu = [
            {
                "cnt": x.get("cnt"),
                "comm": str(x.get("comm", ""))[:24],
                "cmd": str(x.get("cmd", ""))[:60],
                "cwd": str(x.get("cwd", ""))[:40],
                "par": str(x.get("par", ""))[:24],
                "par_cmd": str(x.get("par_cmd", ""))[:40],
            }
            for x in (g.get("npu") or [])[:4]
        ]
        slim_lnch = [
            {
                "comm": str(x.get("comm", ""))[:24],
                "cmd": str(x.get("cmd", ""))[:60],
            }
            for x in (g.get("lnch") or [])[:3]
        ]
        slim.append({
            "workers": g.get("workers"),
            "occ": g.get("occ"),
            "npu": slim_npu,
            "lnch": slim_lnch,
        })
    report["groups"] = slim
    report["trimmed"] = True
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
    while len(raw.encode("utf-8")) > 6000 and report["groups"]:
        report["groups"].pop()
        raw = json.dumps(report, ensure_ascii=False, separators=(",", ":"))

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
