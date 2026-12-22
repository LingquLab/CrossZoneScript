#!/usr/bin/env python3
"""Fast NPU idle checker for ModelArts multi-worker clusters.

Reads worker_info.json (same directory by default) and prints:
    NPU空闲: <m>/<n>
Use --detail for per-worker breakdown, --json for machine-readable output,
and --save-ports to persist auto-discovered worker SSH ports back to worker_info.json.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time


REMOTE_PROBE = r'''
import concurrent.futures, json, os, re, socket, subprocess

workers = __WORKERS__

ssh_conn = os.environ.get("SSH_CONNECTION", "").split()
self_port = int(ssh_conn[3]) if len(ssh_conn) >= 4 and ssh_conn[3].isdigit() else None

def banner_ok(host, port, timeout=0.2):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return s.recv(16).startswith(b"SSH-")
    except OSError:
        return False
    finally:
        s.close()

def probe_port(host, start=30000, end=30200, fb_end=31000):
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for res in ex.map(lambda p: p if banner_ok(host, p, 0.15) else None, range(start, end + 1)):
            if res is not None:
                return res
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for res in ex.map(lambda p: p if banner_ok(host, p, 0.15) else None, range(end + 1, fb_end + 1)):
            if res is not None:
                return res
    return None

def parse_npu_and_ps(text):
    idle = 0
    total = 0
    proc_lines = []
    in_proc = False
    for line in text.splitlines():
        if "Process id" in line and "Process name" in line:
            in_proc = True
            continue
        if not in_proc:
            if re.match(r"^\|\s*\d+\s+\|\s*\S+\s+\|\s*(?:OK|Warn|Alarm|Critical|Unknown)\b", line):
                total += 1
        else:
            if "No running processes found in NPU" in line:
                idle += 1
            else:
                m = re.match(r"^\|\s*(\d+)\s+\|\s*(\d+)\s+\|\s*(\S+)\s+\|\s*(\d+)\s+\|", line)
                if m:
                    proc_lines.append((int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4))))
    if total == 0:
        busy_npus = {p[0] for p in proc_lines}
        total = idle + len(busy_npus)
    return idle, total, proc_lines

def check_one(item):
    idx, w = item
    name = w["name"]
    ip = w["ip"]
    port = w.get("port")
    if idx == 0:
        port = port or self_port
        cmd = ["bash", "-lc", "npu-smi info; echo __PS_SPLIT__; ps -eo pid=,args="]
    else:
        if not port:
            for p in ([self_port] if self_port else []) + [2222, 22]:
                if p and banner_ok(ip, int(p)):
                    port = int(p)
                    break
        if not port:
            port = probe_port(ip)
        if not port:
            return {"name": name, "ip": ip, "port": None, "ok": False, "idle": 0, "total": 0, "error": "sshd port not found"}
        cmd = [
            "ssh", "-n", "-p", str(port),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{ip}", "npu-smi info; echo __PS_SPLIT__; ps -eo pid=,args="
        ]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    except subprocess.TimeoutExpired:
        return {"name": name, "ip": ip, "port": port, "ok": False, "idle": 0, "total": 0, "error": "timeout"}
    if p.returncode != 0:
        err = " | ".join(p.stderr.strip().splitlines()[-2:])
        return {"name": name, "ip": ip, "port": port, "ok": False, "idle": 0, "total": 0, "error": err[:160]}
    parts = p.stdout.split("__PS_SPLIT__", 1)
    npu_out = parts[0]
    ps_out = parts[1] if len(parts) > 1 else ""
    idle, total, procs = parse_npu_and_ps(npu_out)
    pid_cmd = {}
    for ln in ps_out.splitlines():
        sp = ln.strip().split(None, 1)
        if len(sp) == 2 and sp[0].isdigit():
            pid_cmd[int(sp[0])] = sp[1]
    busy_tags = {}
    for _npu, pid, pname, _mem in procs:
        full = pid_cmd.get(pid, pname)
        if "synthetic-training" in full and "train.py" in full:
            tag = "train.py(placeholder)"
        elif "full5_distributed_host" in full:
            tag = "full5_distributed_host"
        elif "combine" in full:
            tag = "combine"
        else:
            tag = pname
        busy_tags[tag] = busy_tags.get(tag, 0) + 1
    return {
        "name": name,
        "ip": ip,
        "port": port,
        "ok": True,
        "idle": idle,
        "total": total,
        "busy_procs": busy_tags,
    }

with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(16, len(workers)))) as ex:
    res = list(ex.map(check_one, enumerate(workers)))

print("__NPU_IDLE_JSON__" + json.dumps({
    "workers": res,
    "idle_npus": sum(r["idle"] for r in res),
    "total_npus": sum(r["total"] for r in res),
    "reachable_workers": sum(1 for r in res if r["ok"]),
    "declared_workers": len(res),
}, ensure_ascii=False))
'''


def pick_ssh_bin() -> str:
    win_ssh = Path("C:/Windows/System32/OpenSSH/ssh.exe")
    if win_ssh.is_file():
        return str(win_ssh)
    return shutil.which("ssh") or "ssh"


def find_key(cfg: dict) -> Path:
    explicit = (cfg.get("key_file") or "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        if not p.is_file():
            raise SystemExit(f"Private key not found: {p}")
        return p
    key_pair = (cfg.get("key_pair") or "").strip().lower()
    if not key_pair:
        raise SystemExit("Neither key_file nor key_pair is set in worker_info.json")
    ssh_dir = Path.home() / ".ssh"
    exact = {key_pair, f"{key_pair}.pem", f"{key_pair}.key", f"id_rsa_{key_pair}"}
    fallback = None
    if ssh_dir.is_dir():
        for item in sorted(ssh_dir.iterdir()):
            if not item.is_file():
                continue
            ln = item.name.lower()
            if ln.endswith(".pub") or ln in {"known_hosts", "config", "authorized_keys"}:
                continue
            if ln in exact:
                return item
            if fallback is None and key_pair in ln:
                fallback = item
    if fallback is not None:
        return fallback
    raise SystemExit(f"Private key matching {key_pair!r} not found in {ssh_dir}")


def main() -> int:
    default_cfg = Path(__file__).resolve().parent / "worker_info.json"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", "-c", type=Path, default=default_cfg, help="Path to worker_info.json")
    parser.add_argument("--detail", "-d", action="store_true", help="Print per-worker idle breakdown")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument("--save-ports", action="store_true", help="Persist discovered worker SSH ports to worker_info.json")
    parser.add_argument("--require-all-idle", action="store_true", help="Exit 1 if not all NPUs are idle")
    parser.add_argument("--timeout", type=int, default=45, help="Overall SSH timeout in seconds")
    args = parser.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    entry = cfg["entry"]
    workers = cfg["workers"]
    key_file = find_key(cfg)
    ssh_bin = pick_ssh_bin()

    py_src = REMOTE_PROBE.replace("__WORKERS__", repr(workers))
    b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}').decode('utf-8'))\""

    cmd = [
        ssh_bin, "-n",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry.get('user', 'root')}@{entry['host']}",
        remote_cmd,
    ]
    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=args.timeout)
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("__NPU_IDLE_JSON__")]
    if proc.returncode != 0 or not lines:
        err = " | ".join(proc.stderr.strip().splitlines()[-3:])
        sys.stderr.write(f"ERROR: entry SSH failed (rc={proc.returncode}): {err}\n")
        return 1

    data = json.loads(lines[-1].removeprefix("__NPU_IDLE_JSON__"))
    data["job_id"] = cfg.get("job_id", "")
    data["elapsed_s"] = round(time.monotonic() - t0, 2)
    m, n = data["idle_npus"], data["total_npus"]
    data["summary"] = f"{m}/{n}"
    data["all_idle"] = (n > 0 and m == n and data["reachable_workers"] == data["declared_workers"])

    if args.save_ports:
        port_map = {w["name"]: w["port"] for w in data["workers"] if w.get("port")}
        changed = False
        for w in cfg["workers"]:
            p = port_map.get(w["name"])
            if p and w.get("port") != p:
                w["port"] = p
                changed = True
        if changed:
            args.config.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"NPU空闲: {m}/{n}")
        if args.detail:
            print(f"job_id={data['job_id']} | workers={data['reachable_workers']}/{data['declared_workers']} | elapsed={data['elapsed_s']}s")
            for w in data["workers"]:
                addr = f"{w['ip']}:{w['port']}" if w.get("port") else w["ip"]
                if not w["ok"]:
                    print(f"  {w['name']} ({addr}): UNREACHABLE ({w.get('error', '')})")
                else:
                    busy = w.get("busy_procs") or {}
                    tag_str = ", ".join(f"{k}x{v}" for k, v in sorted(busy.items())) if busy else "idle"
                    print(f"  {w['name']} ({addr}): {w['idle']}/{w['total']} idle [{tag_str}]")

    if args.require_all_idle and not data["all_idle"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
