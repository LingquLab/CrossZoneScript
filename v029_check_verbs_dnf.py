#!/usr/bin/env python3
"""Check driver-build-view/include and fetch rdma-core-devel headers via OS dnf + rpm2cpio into user tmp dir."""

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

PY = r'''import json, os, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
drv_inc = Path(cfg["drv_view"]) / "include"
drv_inc_ls = sorted(os.listdir(drv_inc))[:30] if drv_inc.is_dir() else []
out_dir = Path(cfg["verbs_dir"])
rpm_dir = out_dir / "rpms"
sdk_dir = out_dir / "usr"
rpm_dir.mkdir(parents=True, exist_ok=True)

def run_sh(cmd, t=60):
    try:
        r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", str(exc)[:140]

# Check if already extracted
vh = sdk_dir / "include/infiniband/verbs.h"
res = {"drv_inc_ls": drv_inc_ls, "pre_exists": vh.is_file()}
if not vh.is_file():
    # Try dnf download rdma-core-devel (and libibverbs-devel if separate) into user dir
    rc_dl, so_dl, se_dl = run_sh(f"dnf download --destdir={str(rpm_dir)!r} rdma-core-devel libibverbs-devel 2>&1 || dnf download --destdir={str(rpm_dir)!r} rdma-core-devel 2>&1", 60)
    rpms = sorted(p.name for p in rpm_dir.glob("*.rpm"))
    res["dl_rc"] = rc_dl
    res["rpms"] = rpms
    res["dl_tail"] = ((so_dl + "\n" + se_dl)[-400:]) if not rpms else ""
    if rpms:
        for rn in rpms:
            run_sh(f"cd {str(out_dir)!r} && rpm2cpio {str(rpm_dir / rn)!r} | cpio -idmu 2>/dev/null", 30)
    if not vh.is_file():
        # Fallback: ask dnf what provides verbs.h
        rc_p, so_p, se_p = run_sh("dnf provides '*/infiniband/verbs.h' 2>&1 | head -n 20", 30)
        res["provides_rc"] = rc_p
        res["provides_out"] = (so_p + "\n" + se_p)[:300]

# Check if verbs.h now exists
res["verbs_h_exists"] = vh.is_file()
res["verbs_inc"] = str(sdk_dir / "include") if vh.is_file() else ""
print("BVD")
print(json.dumps(res))
print("EVD")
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
        [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"python3 -B - {shlex.quote(json.dumps(args['cfg']))}"],
        input=PY, capture_output=True, text=True, timeout=120, creationflags=NO_WIN,
    )
    so = (r.stdout or "").replace("\r", "")
    if "BVD\n" in so and "EVD" in so:
        sys.stdout.write(so.split("BVD\n", 1)[1].split("EVD", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": (r.stderr or "")[-200:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
