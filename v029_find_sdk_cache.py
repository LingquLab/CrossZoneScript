#!/usr/bin/env python3
"""Check /home/ma-user/work on nb_31354 (unclipped) and green local caches for cached aarch64 verbs/driver SDKs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NB_PY = r'''import json, os
from pathlib import Path

def safe_ls(p):
    try:
        return sorted(os.listdir(p))
    except OSError:
        return []

w_all = safe_ls("/home/ma-user/work")
hits_w = [n for n in w_all if any(k in n.lower() for k in ("tile", "verb", "rdma", "drv", "sdk", "h30", "f00", "c00", "strag", "wheel", "deb", "rpm"))]
sub_hits = {}
for name in hits_w[:25]:
    p = f"/home/ma-user/work/{name}"
    if os.path.isdir(p):
        sub_hits[name] = safe_ls(p)[:25]
# Check /usr/include and /usr/local for any rdma/ibv headers
usr_hits = [n for n in safe_ls("/usr/include") if any(k in n.lower() for k in ("ib", "rdma", "verb", "urma", "mlx"))]
# Check if dnf/yum/apt cache exists
yum_cache = safe_ls("/var/cache/dnf") + safe_ls("/var/cache/yum")
# Check persistent work dir and system caches
print("BSH")
print(json.dumps({
    "work_tail": w_all[25:],
    "work_hits": hits_w,
    "sub_hits": sub_hits,
    "usr_hits": usr_hits,
    "yum_cache": yum_cache[:10],
    "home_dirs": safe_ls("/home/ma-user")[:30],
    "cann_drv_inc": Path("/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver").is_dir(),
    "cann_ibv": Path("/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/infiniband/verbs.h").is_file(),
    "cann_hccs": safe_ls("/usr/local/Ascend/cann-9.2.2/aarch64-linux/include")[:30],
    "has_rpm_tool": shutil.which("rpm2cpio") or "",
    "has_dnf": shutil.which("dnf") or "",
}))
print("ESH")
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
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
        input=NB_PY.replace("shutil.which", "__import__('shutil').which"),
        capture_output=True, text=True, timeout=30, creationflags=NO_WIN,
    )
    so = (r.stdout or "").replace("\r", "")
    nb_out = json.loads(so.split("BSH\n", 1)[1].split("ESH", 1)[0].strip()) if "BSH\n" in so and "ESH" in so else {"rc": r.returncode, "err": (r.stderr or "")[-200:]}

    # Also check green local build cache dirs for any verbs/driver rpms or sdk tarballs
    green_hits = {}
    for root in (
        r"D:\workspace\TileXR\.worktrees\hierarchical-clock-8192-test\build",
        r"D:\tmp",
    ):
        p = Path(root)
        if p.is_dir():
            green_hits[root] = sorted(x.name for x in p.iterdir() if any(k in x.name.lower() for k in ("verb", "rdma", "drv", "sdk", "rpm", "wheel02")))[:30]
    sys.stdout.write(json.dumps({"nb": nb_out, "green": green_hits}, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
