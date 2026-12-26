#!/usr/bin/env python3
"""Read-only check for verbs.h, driver-sdk, cmake/ninja, torch/gloo on build notebooks and port 30094."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NB_SCAN = r'''import glob, json, os, shutil, subprocess
from pathlib import Path

def run_sh(cmd, t=20):
    try:
        r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)
        return (r.stdout or "").strip()
    except Exception:
        return ""

verbs_hits = sorted(set(
    glob.glob("/usr/include/infiniband/verbs.h")
    + glob.glob("/tmp/**/infiniband/verbs.h", recursive=True)
    + glob.glob("/home/ma-user/work/**/infiniband/verbs.h", recursive=True)
    + glob.glob("/home/ma-user/**/verbs-sdk/**/verbs.h", recursive=True)
))[:12]
drv_hits = sorted(set(
    glob.glob("/tmp/*/driver-sdk/include")
    + glob.glob("/home/ma-user/work/**/driver-sdk/include", recursive=True)
))[:8]
tmp_dirs = sorted(p.name for p in Path("/tmp").iterdir() if p.is_dir() and any(k in p.name for k in ("tilexr", "verbs", "driver", "h30")))[:20] if Path("/tmp").is_dir() else []
work_dirs = sorted(p.name for p in Path("/home/ma-user/work").iterdir() if p.is_dir())[:20] if Path("/home/ma-user/work").is_dir() else []
rpm_or_deb = run_sh("ls /home/ma-user/work /tmp 2>/dev/null | grep -iE 'verbs|rdma|ofed|driver|deb|rpm|tar' | head -n 15")
py_c = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11"
torch_s = run_sh(f"{py_c} -B -c 'import torch, torch.distributed as d; print(torch.__version__, d.is_gloo_available())' 2>&1") if Path(py_c).is_file() else ""
smi = run_sh("npu-smi info", 10)
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
print("BNJ")
print(json.dumps({
    "host": os.uname().nodename,
    "idle": idle,
    "cmake": shutil.which("cmake") or "",
    "ninja": shutil.which("ninja") or "",
    "gxx": run_sh("g++ --version | head -n 1"),
    "verbs_hits": verbs_hits,
    "drv_hits": drv_hits,
    "tmp_dirs": tmp_dirs,
    "work_dirs": work_dirs,
    "pkg_hints": rpm_or_deb.splitlines()[:12],
    "torch": torch_s.splitlines()[-1] if torch_s else "",
    "sfsturbo": Path("/mnt/sfsturbo/tilexr").is_dir(),
    "cann_dirs": sorted(p.name for p in Path("/usr/local/Ascend").iterdir() if p.is_dir()) if Path("/usr/local/Ascend").is_dir() else [],
}))
print("ENJ")
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    host = args["entry_host"]
    opts = [
        "-F", "none", "-T", "-i", args["key_path"],
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]
    out = {"notebooks": {}, "extra_jobs": {}}
    for p in args.get("job_ports", []):
        try:
            with socket.create_connection((host, int(p)), timeout=2.5):
                out["extra_jobs"][str(p)] = "tcp_open"
        except Exception as exc:
            out["extra_jobs"][str(p)] = type(exc).__name__
    for item in args.get("notebooks", []):
        name, port, user = item["name"], int(item["port"]), item["user"]
        try:
            with socket.create_connection((host, port), timeout=3.0):
                pass
            r = subprocess.run(
                [ssh_bin, *opts, "-p", str(port), f"{user}@{host}", "python3 -B -"],
                input=NB_SCAN, capture_output=True, text=True, timeout=60, creationflags=NO_WIN,
            )
            so = (r.stdout or "").replace("\r", "")
            if "BNJ\n" in so and "ENJ" in so:
                out["notebooks"][name] = json.loads(so.split("BNJ\n", 1)[1].split("ENJ", 1)[0].strip())
            else:
                out["notebooks"][name] = {"rc": r.returncode, "err": (r.stderr or "")[-140:]}
        except Exception as exc:
            out["notebooks"][name] = {"reachable": False, "err": type(exc).__name__}
    sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
