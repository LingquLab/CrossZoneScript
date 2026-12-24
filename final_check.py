#!/usr/bin/env python3
"""Generic silent-SSH final /proc leftover & idle check across all touched nodes and peer."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

CHECK_PY = """import json, os, subprocess
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
me = os.getpid()
left = []
for p in os.listdir("/proc"):
    if not p.isdigit() or int(p) == me:
        continue
    try:
        c = open(f"/proc/{p}/cmdline", "rb").read().decode("utf-8", "replace")
    except OSError:
        continue
    if any(k in c for k in ("pretrain_omni", "launch_omni", "tilexr-straggler")):
        left.append(int(p))
print("BFC")
print(json.dumps({"host": os.uname().nodename, "idle": idle, "leftover": left}))
print("EFC")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        c_ssh = [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}"]
        p_ssh = [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        wport = int(args.get("wport", 2222))

        def one(item):
            wi, ip = int(item[0]), item[1]
            cmd = "python3 -B -" if wi == 0 else (
                f"ssh -F none -T -i /root/.ssh/id_rsa -p {wport} "
                "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
                "-o BatchMode=yes -o ConnectTimeout=8 -o LogLevel=ERROR "
                f"root@{ip} 'python3 -B -'"
            )
            r = subprocess.run(c_ssh + [cmd], input=CHECK_PY.encode("utf-8"), capture_output=True, timeout=25, creationflags=NO_WIN)
            so = r.stdout.decode("utf-8", "replace").replace("\r", "")
            return str(wi), json.loads(so.split("BFC\n", 1)[1].split("EFC", 1)[0].strip()) if "BFC\n" in so and "EFC" in so else {"rc": r.returncode}

        workers = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(args["nodes"])) as ex:
            for k, v in ex.map(one, args["nodes"]):
                workers[k] = v
        rp = subprocess.run(p_ssh + ["python3 -B -"], input=CHECK_PY.encode("utf-8"), capture_output=True, timeout=25, creationflags=NO_WIN)
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        peer = json.loads(pso.split("BFC\n", 1)[1].split("EFC", 1)[0].strip()) if "BFC\n" in pso and "EFC" in pso else {"rc": rp.returncode}
        sys.stdout.write(json.dumps({"workers": workers, "peer": peer}, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
