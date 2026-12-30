#!/usr/bin/env python3
"""Deploy, start, inspect, or stop a read-only green-zone multi-node idle NPU poller."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_PG = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

POLLER_PY = r'''#!/usr/bin/env python3
"""Read-only periodic idle NPU poller for ModelArts multi-node training jobs."""

from __future__ import annotations

import argparse
import concurrent.futures
from datetime import datetime
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PROBE = r"""import concurrent.futures, json, os, re, subprocess
from pathlib import Path

def local_info():
    s = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
    idle = sum(1 for l in s.splitlines() if "No running processes found in NPU" in l)
    busy_n = sum(
        1 for l in s.splitlines()
        if l.strip().startswith("|")
        and re.search(r"\|\s*\d+\s+\|\s*\d+\s+\|", l)
        and "No running" not in l
        and "Process id" not in l
    )
    me = os.getpid()
    tags = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            c = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        for k in ("a5_zerocopy", "a5_clock", "perf_pr", "pretrain_omni", "torchrun", "txr_hog_"):
            if k in c:
                tags.add(k)
    return {"idle": idle, "busy_n": busy_n, "tags": sorted(tags)}

vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
rt_p = Path("/user/config/jobstart_hccl.json")
l1_map = {}
if rt_p.is_file():
    rt = json.loads(rt_p.read_bytes())
    for d in rt.get("rank_list", []):
        ni = int(str(d["rank_id"])) // 8
        if ni not in l1_map:
            l1_map[ni] = next((str(lv.get("net_instance_id", ""))[:8] for lv in d.get("level_list", []) if int(lv.get("net_layer", -1)) == 1), "")

node_code = (
    "import json, os, re, subprocess\n"
    "s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
    "busy_n=sum(1 for l in s.splitlines() if l.strip().startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|',l) and 'No running' not in l and 'Process id' not in l)\n"
    "me=os.getpid(); tags=set()\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid)==me: continue\n"
    "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  for k in ('a5_zerocopy','a5_clock','perf_pr','pretrain_omni','torchrun','txr_hog_'):\n"
    "    if k in c: tags.add(k)\n"
    "print('BP'); print(json.dumps({'idle':idle,'busy_n':busy_n,'tags':sorted(tags)})); print('EP')\n"
)

def chk(item):
    ni, host = item
    if ni == 0:
        return str(ni), {"ok": True, "l1": l1_map.get(ni, ""), **local_info()}
    av = [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{host}", "python3 -B -",
    ]
    try:
        r = subprocess.run(av, input=node_code, capture_output=True, text=True, timeout=18)
        so = (r.stdout or "").replace("\r", "")
        if "BP\n" in so and "\nEP" in so:
            return str(ni), {"ok": True, "l1": l1_map.get(ni, ""), **json.loads(so.split("BP\n", 1)[1].split("\nEP", 1)[0].strip())}
        return str(ni), {"ok": False, "l1": l1_map.get(ni, ""), "rc": r.returncode}
    except Exception as exc:
        return str(ni), {"ok": False, "l1": l1_map.get(ni, ""), "err": type(exc).__name__}

if vc:
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(vc))) as ex:
        workers = dict(ex.map(chk, list(enumerate(vc))))
else:
    workers = {"0": {"ok": True, "l1": "", **local_info()}}
print("BP")
print(json.dumps({"host": os.uname().nodename.split(".")[0], "worker_count": len(workers), "workers": workers}))
print("EP")
"""


def _tcp_open(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


def _probe_target(target: dict, cfg: dict) -> dict:
    name = target["name"]
    host = target["host"]
    port = int(target["port"])
    user = target.get("user", "root")
    ok, msg = _tcp_open(host, port, 3.0)
    if not ok:
        return {"name": name, "reachable": False, "tcp": msg}
    cmd = [
        cfg["ssh_bin"], "-F", "none", "-T", "-i", cfg["key_path"], "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
        "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"{user}@{host}", "python3 -B -",
    ]
    try:
        r = subprocess.run(cmd, input=REMOTE_PROBE, capture_output=True, text=True, timeout=40, creationflags=NO_WIN)
    except Exception as exc:
        return {"name": name, "reachable": True, "ssh_ok": False, "err": type(exc).__name__}
    so = (r.stdout or "").replace("\r", "")
    if "BP\n" not in so or "\nEP" not in so:
        return {"name": name, "reachable": True, "ssh_ok": False, "rc": r.returncode}
    data = json.loads(so.split("BP\n", 1)[1].split("\nEP", 1)[0].strip())
    workers = data.get("workers", {})
    by_sp = {}
    idle_map = {}
    busy_tags = set()
    for k in sorted(workers, key=lambda x: int(x)):
        w = workers[k]
        idle_map[k] = w.get("idle") if w.get("ok") else -1
        for tg in w.get("tags") or []:
            busy_tags.add(tg)
        if w.get("ok") and w.get("idle") == 8 and w.get("busy_n", 0) == 0 and not w.get("tags"):
            sp = w.get("l1") or "default"
            by_sp.setdefault(sp, []).append(int(k))
    groups_8 = {sp: idxs for sp, idxs in by_sp.items() if len(idxs) >= 8}
    groups_4 = {sp: idxs for sp, idxs in by_sp.items() if len(idxs) >= 4}
    clean_idle = sorted(i for idxs in by_sp.values() for i in idxs)
    return {
        "name": name,
        "reachable": True,
        "ssh_ok": True,
        "worker_count": data.get("worker_count", 0),
        "idle_cards": idle_map,
        "clean_idle_nodes": clean_idle,
        "clean_idle_count": len(clean_idle),
        "idle_4_by_sp": groups_4,
        "idle_8_by_sp": groups_8,
        "busy_tags": sorted(busy_tags),
    }


def _atomic_write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))


def _append_log(path: Path, obj: dict) -> None:
    with path.open("a", encoding="utf-8", newline="\n") as fp:
        fp.write(json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "\n")


def _fmt_line(snap: dict) -> str:
    parts = [snap["ts"], f"r{snap['round']}", snap["status"]]
    for name, d in snap["targets"].items():
        if not d.get("reachable"):
            parts.append(f"{name}=OFFLINE")
        elif not d.get("ssh_ok"):
            parts.append(f"{name}=SSH_ERR")
        else:
            cnt = d["clean_idle_count"]
            tot = d["worker_count"]
            nodes = d["clean_idle_nodes"]
            tags = ",".join(d["busy_tags"]) if d["busy_tags"] else "-"
            parts.append(f"{name}={cnt}/{tot}_idle nodes={nodes} tags={tags}")
    return " | ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--once", action="store_true")
    ns = ap.parse_args()

    cfg_path = Path(ns.config)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    out_dir = Path(cfg["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    log_jsonl = out_dir / "poll_950dt_idle.jsonl"
    log_txt = out_dir / "poll_950dt_idle.log"
    latest_json = out_dir / "poll_950dt_idle_latest.json"
    pid_file = out_dir / "poll_950dt_idle.pid"
    stop_file = out_dir / "poll_950dt_idle.stop"

    if stop_file.exists():
        stop_file.unlink()
    pid_file.write_text(str(os.getpid()) + "\n", encoding="utf-8")

    interval_s = max(15, int(cfg.get("interval_s", 60)))
    confirm_s = max(0, int(cfg.get("confirm_s", 10)))
    min_nodes = int(cfg.get("min_idle_nodes", 8))
    max_minutes = int(cfg.get("max_minutes", 120))
    deadline = None if max_minutes <= 0 else (time.monotonic() + max_minutes * 60.0)
    targets = list(cfg["targets"])
    rd = 0

    try:
        while True:
            rd += 1
            t_start = time.monotonic()
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(targets))) as ex:
                res_list = list(ex.map(lambda t: _probe_target(t, cfg), targets))
            tmap = {d["name"]: d for d in res_list}

            hits = []
            for t in targets:
                d = tmap[t["name"]]
                if d.get("ssh_ok"):
                    key = "idle_8_by_sp" if min_nodes >= 8 else "idle_4_by_sp"
                    if d.get(key):
                        hits.append((t, d[key]))

            status = "BUSY"
            confirmed_hit = None
            if hits and confirm_s > 0:
                time.sleep(confirm_s)
                t_cand, sp_cand = hits[0]
                d2 = _probe_target(t_cand, cfg)
                tmap[t_cand["name"]] = d2
                key = "idle_8_by_sp" if min_nodes >= 8 else "idle_4_by_sp"
                if d2.get("ssh_ok") and d2.get(key):
                    status = f"FOUND_IDLE_{min_nodes}"
                    confirmed_hit = {"target": t_cand["name"], "by_sp": d2[key]}
                else:
                    status = "TRANSIENT_IDLE"
            elif hits:
                status = f"FOUND_IDLE_{min_nodes}"
                confirmed_hit = {"target": hits[0][0]["name"], "by_sp": hits[0][1]}

            snap = {
                "ts": ts,
                "pid": os.getpid(),
                "round": rd,
                "status": status,
                "min_idle_nodes": min_nodes,
                "interval_s": interval_s,
                "confirmed_hit": confirmed_hit,
                "targets": tmap,
            }
            _atomic_write_json(latest_json, snap)
            _append_log(log_jsonl, snap)
            line = _fmt_line(snap)
            with log_txt.open("a", encoding="utf-8", newline="\n") as fp:
                fp.write(line + "\n")
            if ns.once:
                print(line, flush=True)
                return 0
            if confirmed_hit is not None:
                return 0
            if stop_file.exists():
                snap["status"] = "STOPPED_BY_FLAG"
                _atomic_write_json(latest_json, snap)
                with log_txt.open("a", encoding="utf-8", newline="\n") as fp:
                    fp.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | r{rd} | STOPPED_BY_FLAG\n")
                return 0
            if deadline is not None and time.monotonic() >= deadline:
                snap["status"] = "TIMEOUT_MAX_MINUTES"
                _atomic_write_json(latest_json, snap)
                with log_txt.open("a", encoding="utf-8", newline="\n") as fp:
                    fp.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | r{rd} | TIMEOUT_MAX_MINUTES\n")
                return 0

            wait_s = max(1.0, interval_s - (time.monotonic() - t_start))
            end_wait = time.monotonic() + wait_s
            while time.monotonic() < end_wait:
                if stop_file.exists():
                    break
                time.sleep(min(1.0, end_wait - time.monotonic()))
    finally:
        if pid_file.exists():
            try:
                if pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    pid_file.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _clean(t: object, lim: int = 240) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    r = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, timeout=10, creationflags=NO_WIN,
    )
    out = (r.stdout or "").strip()
    return f'"{pid}"' in out


def _read_pid(pid_file: Path) -> int | None:
    if not pid_file.is_file():
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except ValueError:
        return None
    return pid if _pid_alive(pid) else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    mode = args.get("mode", "deploy_and_start")
    out_dir = Path(args["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    script_path = out_dir / "poll_950dt_idle.py"
    cfg_path = out_dir / "poll_950dt_cfg.json"
    pid_file = out_dir / "poll_950dt_idle.pid"
    stop_file = out_dir / "poll_950dt_idle.stop"
    latest_json = out_dir / "poll_950dt_idle_latest.json"
    log_txt = out_dir / "poll_950dt_idle.log"
    err_log = out_dir / "poll_950dt_idle.err"

    if mode == "status":
        pid = _read_pid(pid_file)
        latest = json.loads(latest_json.read_text(encoding="utf-8")) if latest_json.is_file() else None
        tail = log_txt.read_text(encoding="utf-8", errors="replace").splitlines()[-10:] if log_txt.is_file() else []
        sys.stdout.write(json.dumps({"running_pid": pid, "latest": latest, "log_tail": tail}, ensure_ascii=True) + "\n")
        return 0

    if mode == "stop":
        stop_file.write_text("stop\n", encoding="utf-8")
        for _ in range(10):
            if _read_pid(pid_file) is None:
                break
            time.sleep(0.5)
        sys.stdout.write(json.dumps({"stopped": _read_pid(pid_file) is None, "stop_file": str(stop_file)}, ensure_ascii=True) + "\n")
        return 0

    # deploy_and_start
    script_path.write_text(POLLER_PY, encoding="utf-8", newline="\n")
    cfg = dict(args["poll_cfg"])
    cfg["out_dir"] = str(out_dir)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=True, indent=1) + "\n", encoding="utf-8", newline="\n")
    bat_path = out_dir / "start_poll_idle.bat"
    bat_path.write_text(
        f'@echo off\n"{sys.executable}" -B "{script_path}" --config "{cfg_path}"\n',
        encoding="utf-8", newline="\r\n",
    )

    existing_pid = _read_pid(pid_file)
    if existing_pid is not None and args.get("restart", False):
        stop_file.write_text("stop\n", encoding="utf-8")
        for _ in range(12):
            if _read_pid(pid_file) is None:
                break
            time.sleep(0.5)
        existing_pid = _read_pid(pid_file)

    started = False
    pid = existing_pid
    if pid is None and args.get("start", True):
        if stop_file.exists():
            stop_file.unlink()
        old_mtime = latest_json.stat().st_mtime if latest_json.is_file() else 0.0
        with err_log.open("ab") as efp:
            proc = subprocess.Popen(
                [sys.executable, "-B", str(script_path), "--config", str(cfg_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=efp,
                close_fds=True,
                creationflags=NO_WIN | NEW_PG,
            )
        pid = proc.pid
        started = True
        for _ in range(50):
            if latest_json.is_file() and latest_json.stat().st_mtime > old_mtime:
                break
            if proc.poll() is not None:
                break
            time.sleep(0.5)

    latest = json.loads(latest_json.read_text(encoding="utf-8")) if latest_json.is_file() else None
    err_tail = _clean(err_log.read_text(encoding="utf-8", errors="replace")[-300:], 300) if err_log.is_file() else ""
    res = {
        "deployed": True,
        "started": started,
        "pid": pid,
        "alive": _pid_alive(pid) if pid else False,
        "python": sys.executable,
        "script_path": str(script_path),
        "cfg_path": str(cfg_path),
        "bat_path": str(bat_path),
        "log_txt": str(log_txt),
        "latest_json": str(latest_json),
        "round1": latest,
        "err_tail": err_tail,
    }
    sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
