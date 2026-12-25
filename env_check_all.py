#!/usr/bin/env python3
"""Generic read-only availability and idle-NPU checker for SSH notebook and multi-worker job endpoints."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PY = r'''import concurrent.futures, importlib.metadata as md, json, os, re, subprocess
from pathlib import Path

def chk_local():
    s = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
    idle = sum(1 for l in s.splitlines() if "No running processes found in NPU" in l)
    busy = []
    for l in s.splitlines():
        ls = l.strip()
        if ls.startswith("|") and re.search(r"\|\s*\d+\s+\|\s*\d+\s+\|", ls) and "No running" not in ls and "Process id" not in ls:
            busy.append(ls[:72])
    ver = None
    for mod in ("tilexr-straggler",):
        try:
            ver = md.version(mod)
        except Exception:
            pass
    return {"host": os.uname().nodename, "idle": idle, "ver": ver, "busy_n": len(busy), "busy0": busy[0] if busy else ""}

out = chk_local()
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
rt_p = Path("/user/config/jobstart_hccl.json")
if vc and rt_p.is_file():
    rt = json.loads(rt_p.read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    nodes = []
    for ni, h in enumerate(vc):
        d0 = by_rank.get(ni * 8, {})
        l1 = next((str(lv.get("net_instance_id"))[:8] for lv in d0.get("level_list", []) if int(lv.get("net_layer")) == 1), "")
        nodes.append((ni, h, l1))
    py_bin = os.environ.get("PY_BIN", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11")
    code = (
        "import importlib.metadata as md, json, re, subprocess\n"
        "s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
        "busy=[l.strip()[:68] for l in s.splitlines() if l.strip().startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|',l) and 'No running' not in l and 'Process id' not in l]\n"
        "try: ver=md.version('tilexr-straggler')\n"
        "except Exception: ver=None\n"
        "print('BJ'); print(json.dumps({'idle':idle,'ver':ver,'busy_n':len(busy),'busy0':busy[0] if busy else ''})); print('EJ')\n"
    )
    def run_w(item):
        ni, h, l1 = item
        if ni == 0:
            return ni, {"l1": l1, "idle": out["idle"], "ver": out["ver"], "busy0": out["busy0"], "ok": True}
        cmd = [
            "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
            f"root@{h}", f"{py_bin} -B -",
        ]
        try:
            r = subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=18)
            so = (r.stdout or "").replace("\r", "")
            if "BJ\n" in so and "EJ" in so:
                return ni, {"ok": True, "l1": l1, **json.loads(so.split("BJ\n", 1)[1].split("EJ", 1)[0].strip())}
            return ni, {"ok": False, "l1": l1, "rc": r.returncode}
        except Exception as exc:
            return ni, {"ok": False, "l1": l1, "err": str(exc)[:60]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(nodes))) as ex:
        wres = dict(ex.map(run_w, nodes))
    out["worker_count"] = len(nodes)
    out["workers"] = {str(k): v for k, v in sorted(wres.items())}

print("BJ")
print(json.dumps(out))
print("EJ")
'''


def _clean(t: object, lim: int = 200) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _tcp_open(host: str, port: int, timeout: float = 4.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args["ssh_bin"]
        key_path = args["key_path"]
        py_bin = args.get("python_bin", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11")
        targets = args["targets"]

        def probe_one(t: dict):
            name = t["name"]
            host = t["host"]
            port = int(t["port"])
            user = t["user"]
            ok, msg = _tcp_open(host, port, 4.0)
            if not ok:
                return name, {"reachable": False, "tcp": msg}
            cmd = [
                ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
                f"{user}@{host}", f"PY_BIN={py_bin} {py_bin} -B -",
            ]
            try:
                r = subprocess.run(cmd, input=REMOTE_PY, capture_output=True, text=True, timeout=45, creationflags=NO_WIN)
            except Exception as exc:
                # Fallback to plain python3 if PyTorch-2.10.0 env path differs
                return name, {"reachable": True, "ssh_ok": False, "err": _clean(exc, 120)}
            so = (r.stdout or "").replace("\r", "")
            if "BJ\n" in so and "EJ" in so:
                info = json.loads(so.split("BJ\n", 1)[1].split("EJ", 1)[0].strip())
                return name, {"reachable": True, "ssh_ok": True, **info}
            # Fallback to system python3 (e.g. notebook with different conda path)
            cmd[-1] = "python3 -B -"
            try:
                r2 = subprocess.run(cmd, input=REMOTE_PY, capture_output=True, text=True, timeout=45, creationflags=NO_WIN)
                so2 = (r2.stdout or "").replace("\r", "")
                if "BJ\n" in so2 and "EJ" in so2:
                    info = json.loads(so2.split("BJ\n", 1)[1].split("EJ", 1)[0].strip())
                    return name, {"reachable": True, "ssh_ok": True, "py_fb": True, **info}
                return name, {"reachable": True, "ssh_ok": False, "rc": r.returncode, "rc2": r2.returncode, "err": _clean(r.stderr or r2.stderr, 140)}
            except Exception as exc:
                return name, {"reachable": True, "ssh_ok": False, "rc": r.returncode, "err": _clean(exc, 120)}

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
            results = dict(ex.map(probe_one, targets))

        sys.stdout.write(json.dumps({"results": results}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
