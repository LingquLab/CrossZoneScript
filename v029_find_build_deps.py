#!/usr/bin/env python3
"""Ultra-fast read-only ls/stat scan for verbs.h & driver-sdk on build notebooks (zero find/glob)."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NB_SCAN = r'''import json, os, shutil
from pathlib import Path

def safe_ls(p):
    try:
        return sorted(x.name for x in Path(p).iterdir())[:30]
    except OSError:
        return []

try:
    _all_tmp = sorted(os.listdir("/tmp"))
except OSError:
    _all_tmp = []
tmp_tilexr = [n for n in _all_tmp if any(k in n.lower() for k in ("tilexr", "verb", "rdma", "drv", "h30", "ofed"))][:40]
print("BNJ")
print(json.dumps({
    "host": os.uname().nodename,
    "cmake": shutil.which("cmake") or "",
    "ninja": shutil.which("ninja") or "",
    "usr_verbs_h": Path("/usr/include/infiniband/verbs.h").is_file(),
    "usr_ib_dir": safe_ls("/usr/include/infiniband"),
    "tmp_tilexr": tmp_tilexr,
    "tmp_count": len(_all_tmp),
    "work_dir": safe_ls("/home/ma-user/work"),
    "cann_dirs": safe_ls("/usr/local/Ascend"),
    "lib_ibverbs_exists": any(Path(p).exists() for p in ("/usr/lib64/libibverbs.so", "/usr/lib64/libibverbs.so.1", "/usr/lib/aarch64-linux-gnu/libibverbs.so")),
    "sfsturbo": Path("/mnt/sfsturbo/tilexr").is_dir(),
    "py_311": Path("/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11").is_file(),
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
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
    ]
    def chk_port(p):
        try:
            with socket.create_connection((host, int(p)), timeout=2.5):
                return str(p), "tcp_open"
        except Exception as exc:
            return str(p), type(exc).__name__

    def chk_nb(item):
        name, port, user = item["name"], int(item["port"]), item["user"]
        try:
            with socket.create_connection((host, port), timeout=2.5):
                pass
            r = subprocess.run(
                [ssh_bin, *opts, "-p", str(port), f"{user}@{host}", "python3 -B -"],
                input=NB_SCAN, capture_output=True, text=True, timeout=20, creationflags=NO_WIN,
            )
            so = (r.stdout or "").replace("\r", "")
            if "BNJ\n" in so and "ENJ" in so:
                return name, json.loads(so.split("BNJ\n", 1)[1].split("ENJ", 1)[0].strip())
            return name, {"rc": r.returncode, "err": (r.stderr or "")[-140:]}
        except Exception as exc:
            return name, {"err": type(exc).__name__}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        extra = dict(ex.map(chk_port, args.get("job_ports", [])))
        nbs = dict(ex.map(chk_nb, args.get("notebooks", [])))
    sys.stdout.write(json.dumps({"extra_jobs": extra, "notebooks": nbs}, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
