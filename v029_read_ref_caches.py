#!/usr/bin/env python3
"""Read reference CMakeCache.txt flags from caller-specified persistent work dirs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PY = r'''import json, os, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
hits = {}
for c in cfg.get("caches", []):
    p = Path(c)
    if p.is_file():
        lines = [l.strip() for l in p.read_text(encoding="utf-8", errors="replace").splitlines()
                 if any(k in l for k in ("CMAKE_CXX_FLAGS:", "TILEXR_IBV_EXTEND_INCLUDE:", "ASCEND_DRIVER_PATH:", "TILEXR_HAVE_IBVERBS"))]
        hits[c] = lines
dirs = {}
for d in cfg.get("dirs", []):
    p = Path(d)
    dirs[d] = sorted(os.listdir(p))[:30] if p.is_dir() else []
rdma_inc = sorted(os.listdir("/usr/include/rdma")) if Path("/usr/include/rdma").is_dir() else []
print("BRC")
print(json.dumps({"caches": hits, "dirs": dirs, "rdma_inc": rdma_inc[:20]}))
print("ERC")
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"python3 -B - {shlex.quote(json.dumps(args['scan_cfg']))}"],
        input=PY, capture_output=True, text=True, timeout=30, creationflags=NO_WIN,
    )
    so = (r.stdout or "").replace("\r", "")
    if "BRC\n" in so and "ERC" in so:
        sys.stdout.write(so.split("BRC\n", 1)[1].split("ERC", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": (r.stderr or "")[-200:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
