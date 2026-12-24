#!/usr/bin/env python3
"""Generic silent-SSH live scanner for all worker nodes and optional peer notebook."""

from __future__ import annotations

import argparse
import base64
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

NODE_PY = """import json, subprocess
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=12).stdout
lines = smi.splitlines()
idle = sum(1 for l in lines if "No running processes found in NPU" in l)
procs = []
in_proc = False
for l in lines:
    if "Process id" in l:
        in_proc = True
        continue
    if in_proc and l.startswith("|") and "No running" not in l and "====" not in l:
        s = l.strip()
        if s and not s.startswith("| NPU"):
            procs.append(s[:110])
print("BN")
print(json.dumps({"i": idle, "p": procs[:4]}))
print("EN")
"""

REMOTE_SCAN = """import base64, concurrent.futures, json, subprocess
cfg = json.loads(base64.b64decode(CFG_B64).decode("utf-8"))
node_py = base64.b64decode(NODE_B64).decode("utf-8")
wport = int(cfg["wport"])
def one(item):
    wi, ip = item
    av = ["python3", "-B", "-"] if wi == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(wport),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", "python3 -B -",
    ]
    try:
        r = subprocess.run(av, input=node_py, capture_output=True, text=True, timeout=20)
        so = (r.stdout or "").replace("\\r", "")
        if "BN\\n" in so and "EN" in so:
            return str(wi), {"ip": ip, **json.loads(so.split("BN\\n", 1)[1].split("EN", 1)[0].strip())}
        return str(wi), {"ip": ip, "rc": r.returncode}
    except Exception as ex:
        return str(wi), {"ip": ip, "err": str(ex)[:80]}
out = {}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    for k, v in ex.map(one, cfg["ips"]):
        out[k] = v
print("BEGIN_SC")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_SC")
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
        argv = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}", "python3 -B -",
        ]
        cfg_b64 = base64.b64encode(json.dumps({
            "ips": args["ips"],
            "wport": int(args.get("wport", 2222)),
        }).encode("utf-8")).decode("ascii")
        node_b64 = base64.b64encode(NODE_PY.encode("utf-8")).decode("ascii")
        code = f"CFG_B64={cfg_b64!r}\nNODE_B64={node_b64!r}\n" + REMOTE_SCAN
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        res = {}
        if "BEGIN_SC" in so and "END_SC" in so:
            res["cluster"] = json.loads(so.split("BEGIN_SC", 1)[1].split("END_SC", 1)[0].strip())
        else:
            res["cluster_err"] = {"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300)}
        if args.get("peer_port"):
            pargv = [
                ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
                "-o", "LogLevel=ERROR", f"{args.get('peer_user', 'ma-user')}@{args['entry_host']}", "python3 -B -",
            ]
            pr = subprocess.run(pargv, input=NODE_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN)
            pso = pr.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BN\n" in pso and "EN" in pso:
                res["peer"] = json.loads(pso.split("BN\n", 1)[1].split("EN", 1)[0].strip())
            else:
                res["peer_err"] = {"rc": pr.returncode}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
