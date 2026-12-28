#!/usr/bin/env python3
"""Green-local detached poller that waits for 4 workers to become idle and runs v0.2.9 N1/N2 + N3."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
NEW_PG = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

WORKER_SRC = r'''#!/usr/bin/env python3
import datetime
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

REMOTE_PROBE = r"""import concurrent.futures, json, os, re, subprocess
def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]
code = (
    "import json, os, re, subprocess\n"
    "s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
    "busy=sum(1 for l in s.splitlines() if l.strip().startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|',l) and 'No running' not in l and 'Process id' not in l)\n"
    "me=os.getpid(); left=[]\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid)==me: continue\n"
    "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
    "print('BP'); print(json.dumps({'idle':idle,'busy_n':busy,'leftover_n':len(left)})); print('EP')\n"
)
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
idxs = IDX_PLACEHOLDER
def one(idx):
    if idx == 0:
        r = subprocess.run(["python3", "-B", "-"], input=code, capture_output=True, text=True, timeout=20)
    else:
        if idx >= len(vc):
            return str(idx), {"ok": False, "err": "missing_vc_host"}
        r = subprocess.run(_ssh(vc[idx], "python3 -B -"), input=code, capture_output=True, text=True, timeout=22)
    so = (r.stdout or "").replace("\r", "")
    if "BP\n" in so and "EP" in so:
        return str(idx), {"ok": True, **json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())}
    return str(idx), {"ok": False, "rc": r.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(idxs))) as ex:
    res = dict(ex.map(one, idxs))
print("BWP")
print(json.dumps(res))
print("EWP")
"""


def _now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S+08:00")


def _clean(t, lim=240):
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _save_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=True, indent=1), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _log(log_path: Path, msg: str):
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{_now()}] {msg}\n")


def _probe_idle(cfg):
    host = cfg["entry_host"]
    port = int(cfg["entry_port"])
    try:
        with socket.create_connection((host, port), timeout=5.0):
            pass
    except Exception as exc:
        return {"reachable": False, "all_idle": False, "err": type(exc).__name__, "workers": {}}
    idxs = list(cfg["remote_cfg"]["worker_indices"])
    script = REMOTE_PROBE.replace("IDX_PLACEHOLDER", repr(idxs))
    opts = [
        "-F", "none", "-T", "-i", cfg["key_path"], "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]
    try:
        r = subprocess.run(
            [cfg["ssh_bin"], *opts, f"root@{host}", "python3 -B -"],
            input=script.encode("utf-8"), capture_output=True, timeout=40, creationflags=NO_WIN,
        )
    except Exception as exc:
        return {"reachable": False, "all_idle": False, "err": _clean(exc, 120), "workers": {}}
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BWP\n" in so and "EWP" in so:
        w = json.loads(so.split("BWP\n", 1)[1].split("EWP", 1)[0].strip())
        need_n = int(cfg.get("min_idle_workers", len(idxs)))
        idle_idxs = sorted(int(k) for k, v in w.items() if v.get("ok") and v.get("idle") == 8 and v.get("busy_n") == 0 and v.get("leftover_n") == 0)
        return {"reachable": True, "all_idle": len(idle_idxs) >= need_n, "idle_idxs": idle_idxs, "need_n": need_n, "workers": w}
    return {"reachable": False, "all_idle": False, "idle_idxs": [], "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 160), "workers": {}}


def _pin_worker_subset(work_dir: Path, args_name: str, selected_idxs):
    ap = work_dir / args_name
    obj = json.loads(ap.read_text(encoding="utf-8"))
    obj["remote_cfg"]["worker_indices"] = list(selected_idxs)
    _save_json(ap, obj)


def _run_stage(work_dir: Path, entry_name: str, args_name: str, out_path: Path, timeout_s: int):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    r = subprocess.run(
        [sys.executable, "-B", str(work_dir / entry_name), "--args-file", str(work_dir / args_name)],
        capture_output=True, timeout=timeout_s, env=env, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "").strip()
    se = r.stderr.decode("utf-8", "replace").replace("\r", "").strip()
    data = None
    for line in reversed(so.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                break
            except Exception:
                pass
    if data is None:
        data = {"aborted": "bad_stdout", "rc": r.returncode, "err": _clean(se, 300), "tail": _clean(so[-300:], 300)}
    _save_json(out_path, data)
    return r.returncode, data


def main():
    work_dir = Path(sys.argv[1])
    cfg = json.loads((work_dir / "cfg.json").read_text(encoding="utf-8"))
    status_path = work_dir / "status.json"
    log_path = work_dir / "worker.log"
    n12_out = work_dir / "n12_result.json"
    n3_out = work_dir / "n3_result.json"
    poll_s = int(cfg.get("poll_interval_s", 60))
    confirm_s = int(cfg.get("confirm_gap_s", 15))
    max_wait_s = int(cfg.get("max_wait_s", 21600))
    max_unreach = int(cfg.get("max_unreachable_streak", 10))
    max_retries = int(cfg.get("max_race_retries", 5))
    t0 = time.monotonic()

    st = {
        "pid": os.getpid(),
        "state": "polling",
        "started_at": _now(),
        "updated_at": _now(),
        "elapsed_s": 0.0,
        "polls": 0,
        "unreachable_streak": 0,
        "last_probe": None,
        "n12_done": False,
        "n12_status": None,
        "n12_retries": 0,
        "n3_done": False,
        "n3_status": None,
        "n3_retries": 0,
        "note": "",
    }
    _save_json(status_path, st)
    _log(log_path, f"poller started pid={os.getpid()} poll_s={poll_s} confirm_s={confirm_s} max_wait_s={max_wait_s}")

    def wait_until_idle(phase: str):
        while True:
            st["elapsed_s"] = round(time.monotonic() - t0, 1)
            if st["elapsed_s"] > max_wait_s:
                st["state"] = "timeout"
                st["note"] = f"exceeded max_wait_s={max_wait_s} during {phase}"
                st["updated_at"] = _now()
                _save_json(status_path, st)
                _log(log_path, st["note"])
                return False
            pr = _probe_idle(cfg)
            st["polls"] += 1
            st["last_probe"] = pr
            st["updated_at"] = _now()
            st["elapsed_s"] = round(time.monotonic() - t0, 1)
            if not pr.get("reachable"):
                st["unreachable_streak"] += 1
                _log(log_path, f"poll#{st['polls']} unreachable streak={st['unreachable_streak']} err={pr.get('err','')}")
                _save_json(status_path, st)
                if st["unreachable_streak"] >= max_unreach:
                    st["state"] = "stopped_unreachable"
                    st["note"] = f"unreachable {st['unreachable_streak']} consecutive polls"
                    st["updated_at"] = _now()
                    _save_json(status_path, st)
                    return False
                time.sleep(poll_s)
                continue
            st["unreachable_streak"] = 0
            if pr.get("all_idle"):
                cand = set(pr.get("idle_idxs") or [])
                need_n = int(pr.get("need_n") or 4)
                _log(log_path, f"poll#{st['polls']} idle>={need_n} {sorted(cand)} (1/2), confirming in {confirm_s}s")
                _save_json(status_path, st)
                time.sleep(confirm_s)
                pr2 = _probe_idle(cfg)
                st["polls"] += 1
                st["last_probe"] = pr2
                st["updated_at"] = _now()
                st["elapsed_s"] = round(time.monotonic() - t0, 1)
                both = sorted(cand & set(pr2.get("idle_idxs") or []))
                if pr2.get("reachable") and len(both) >= need_n:
                    chosen = both[:need_n]
                    st["selected_workers"] = chosen
                    _log(log_path, f"poll#{st['polls']} confirmed idle (2/2) for {phase}: {chosen}")
                    _save_json(status_path, st)
                    return chosen
                _log(log_path, f"poll#{st['polls']} confirm failed, resuming poll")
            else:
                ws = {k: (v.get("idle"), v.get("busy_n")) for k, v in (pr.get("workers") or {}).items()}
                _log(log_path, f"poll#{st['polls']} busy workers(idle,busy)={ws}")
            _save_json(status_path, st)
            time.sleep(poll_s)

    try:
        while not st["n12_done"]:
            st["state"] = "polling_n12"
            _save_json(status_path, st)
            chosen = wait_until_idle("n12")
            if not chosen:
                return 0
            _pin_worker_subset(work_dir, "n12_args.json", chosen)
            st["state"] = "running_n12"
            st["updated_at"] = _now()
            _save_json(status_path, st)
            _log(log_path, f"launching n12 on workers={chosen}")
            rc, data = _run_stage(work_dir, "run_n12.py", "n12_args.json", n12_out, 960)
            st["updated_at"] = _now()
            st["elapsed_s"] = round(time.monotonic() - t0, 1)
            ab = data.get("aborted")
            if ab == "not_idle" and st["n12_retries"] < max_retries:
                st["n12_retries"] += 1
                st["n12_status"] = f"raced_not_idle_retry_{st['n12_retries']}"
                _log(log_path, f"n12 raced not_idle, retry {st['n12_retries']}/{max_retries}")
                _save_json(status_path, st)
                time.sleep(poll_s)
                continue
            st["n12_done"] = True
            st["n12_status"] = f"aborted:{ab}" if ab else f"ok_rc_{rc}"
            _log(log_path, f"n12 finished status={st['n12_status']}")
            _save_json(status_path, st)
            if ab in ("install_verify_fail", "bad_stdout", "parse_fail"):
                st["state"] = "aborted_n12"
                st["note"] = st["n12_status"]
                _save_json(status_path, st)
                return 0

        time.sleep(5)
        while not st["n3_done"]:
            st["state"] = "polling_n3"
            _save_json(status_path, st)
            chosen = wait_until_idle("n3")
            if not chosen:
                return 0
            _pin_worker_subset(work_dir, "n3_args.json", chosen)
            st["state"] = "running_n3"
            st["updated_at"] = _now()
            _save_json(status_path, st)
            _log(log_path, f"launching n3 on workers={chosen}")
            rc, data = _run_stage(work_dir, "run_n3.py", "n3_args.json", n3_out, 960)
            st["updated_at"] = _now()
            st["elapsed_s"] = round(time.monotonic() - t0, 1)
            ab = data.get("aborted")
            if ab == "not_idle" and st["n3_retries"] < max_retries:
                st["n3_retries"] += 1
                st["n3_status"] = f"raced_not_idle_retry_{st['n3_retries']}"
                _log(log_path, f"n3 raced not_idle, retry {st['n3_retries']}/{max_retries}")
                _save_json(status_path, st)
                time.sleep(poll_s)
                continue
            st["n3_done"] = True
            st["n3_status"] = f"aborted:{ab}" if ab else f"ok_rc_{rc}"
            _log(log_path, f"n3 finished status={st['n3_status']}")
            _save_json(status_path, st)

        st["state"] = "done"
        st["updated_at"] = _now()
        st["elapsed_s"] = round(time.monotonic() - t0, 1)
        _log(log_path, "all stages complete")
        _save_json(status_path, st)
        return 0
    except Exception as exc:
        st["state"] = "error"
        st["note"] = _clean(f"{type(exc).__name__}: {exc}", 300)
        st["updated_at"] = _now()
        _save_json(status_path, st)
        _log(log_path, f"fatal: {st['note']}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _clean(t: object, lim: int = 240) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10, creationflags=NO_WIN)
        return f'"{pid}"' in (r.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    mode = args.get("mode", "status")
    work_dir = Path(args["work_dir"])
    status_path = work_dir / "status.json"
    pid_path = work_dir / "pid.txt"
    log_path = work_dir / "worker.log"
    n12_out = work_dir / "n12_result.json"
    n3_out = work_dir / "n3_result.json"

    if mode == "start":
        work_dir.mkdir(parents=True, exist_ok=True)
        if pid_path.is_file():
            try:
                old_pid = int(pid_path.read_text(encoding="utf-8").strip())
                if _pid_alive(old_pid):
                    st = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
                    sys.stdout.write(json.dumps({"started": False, "reason": "already_running", "pid": old_pid, "status": st}, ensure_ascii=True) + "\n")
                    return 0
            except Exception:
                pass
        # Copy the sibling runner scripts into persistent green-local work_dir so they survive EXEC checkout cleanup.
        here = Path(__file__).resolve().parent
        n12_entry = args.get("n12_entry", "v029_r2_s3_n1n2.py")
        n3_entry = args.get("n3_entry", "v029_r2_s3_n3.py")
        shutil.copy2(here / n12_entry, work_dir / "run_n12.py")
        shutil.copy2(here / n3_entry, work_dir / "run_n3.py")
        (work_dir / "worker.py").write_text(WORKER_SRC, encoding="utf-8")
        common_args = {
            "entry_host": args["entry_host"],
            "entry_port": int(args["entry_port"]),
            "key_path": args["key_path"],
            "python_bin": args["python_bin"],
            "ssh_bin": args["ssh_bin"],
            "remote_cfg": args["remote_cfg"],
        }
        old_stop = None
        for od in args.get("stop_old_dirs") or []:
            op = Path(od) / "pid.txt"
            if op.is_file():
                try:
                    opid = int(op.read_text(encoding="utf-8").strip())
                    if _pid_alive(opid) and os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(opid), "/T", "/F"], capture_output=True, timeout=15, creationflags=NO_WIN)
                        old_stop = {"dir": od, "pid": opid, "killed": True}
                except Exception:
                    pass
        (work_dir / "cfg.json").write_text(json.dumps({
            **common_args,
            "poll_interval_s": int(args.get("poll_interval_s", 60)),
            "confirm_gap_s": int(args.get("confirm_gap_s", 15)),
            "max_wait_s": int(args.get("max_wait_s", 21600)),
            "max_unreachable_streak": int(args.get("max_unreachable_streak", 10)),
            "max_race_retries": int(args.get("max_race_retries", 5)),
            "min_idle_workers": int(args.get("min_idle_workers", 4)),
        }, ensure_ascii=True, indent=1), encoding="utf-8")
        (work_dir / "n12_args.json").write_text(json.dumps(common_args, ensure_ascii=True), encoding="utf-8")
        (work_dir / "n3_args.json").write_text(json.dumps(common_args, ensure_ascii=True), encoding="utf-8")
        for p in (status_path, n12_out, n3_out):
            if p.exists():
                p.unlink()
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        flags = NO_WIN | DETACHED | NEW_PG
        log_fh = (work_dir / "worker_stdio.log").open("ab")
        proc = subprocess.Popen(
            [sys.executable, "-B", str(work_dir / "worker.py"), str(work_dir)],
            stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT,
            close_fds=True, env=env, cwd=str(work_dir), creationflags=flags,
        )
        log_fh.close()
        pid_path.write_text(str(proc.pid), encoding="utf-8")
        time.sleep(3.0)
        alive = _pid_alive(proc.pid)
        st = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-6:] if log_path.is_file() else []
        sys.stdout.write(json.dumps({"started": True, "old_stop": old_stop, "pid": proc.pid, "alive_after_3s": alive, "work_dir": str(work_dir), "status": st, "log_tail": tail}, ensure_ascii=True) + "\n")
        return 0

    if mode == "status":
        pid = int(pid_path.read_text(encoding="utf-8").strip()) if pid_path.is_file() else -1
        alive = _pid_alive(pid)
        st = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-10:] if log_path.is_file() else []
        stdio_p = work_dir / "worker_stdio.log"
        stdio_tail = stdio_p.read_text(encoding="utf-8", errors="replace").splitlines()[-6:] if (not alive or not st) and stdio_p.is_file() else []
        sys.stdout.write(json.dumps({
            "pid": pid,
            "alive": alive,
            "n12_exists": n12_out.is_file(),
            "n12_bytes": n12_out.stat().st_size if n12_out.is_file() else 0,
            "n3_exists": n3_out.is_file(),
            "n3_bytes": n3_out.stat().st_size if n3_out.is_file() else 0,
            "status": st,
            "log_tail": tail,
            "stdio_tail": stdio_tail,
        }, ensure_ascii=True) + "\n")
        return 0

    if mode == "result_n12":
        raw = json.dumps(json.loads(n12_out.read_text(encoding="utf-8")), ensure_ascii=True, separators=(",", ":")) if n12_out.is_file() else "{}"
        sys.stdout.write(raw[:28000] + "\n")
        return 0

    if mode == "result_n3":
        raw = json.dumps(json.loads(n3_out.read_text(encoding="utf-8")), ensure_ascii=True, separators=(",", ":")) if n3_out.is_file() else "{}"
        sys.stdout.write(raw[:28000] + "\n")
        return 0

    if mode == "stop":
        pid = int(pid_path.read_text(encoding="utf-8").strip()) if pid_path.is_file() else -1
        killed = False
        if _pid_alive(pid):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15, creationflags=NO_WIN)
            else:
                os.kill(pid, 15)
            killed = True
        sys.stdout.write(json.dumps({"pid": pid, "killed": killed}, ensure_ascii=True) + "\n")
        return 0

    sys.stdout.write(json.dumps({"error": "unknown_mode", "mode": _clean(mode)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
