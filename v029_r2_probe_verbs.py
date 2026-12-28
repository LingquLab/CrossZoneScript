#!/usr/bin/env python3
"""Read-only check on root job for infiniband/verbs.h, dnf access, toolchain, and persisted SFS deps."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PY = r'''import json, os, re, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
def run_sh(cmd, t=30):
    try:
        r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", type(exc).__name__

usr_ib = Path("/usr/include/infiniband")
ib_files = sorted(os.listdir(usr_ib)) if usr_ib.is_dir() else []
drv_view = Path(cfg["drv_view"])
sfs_verbs = Path(cfg["sfs_verbs"])
cfg_json = Path(cfg["pangu_cfg"])
_, rpm_q, _ = run_sh("rpm -qa | grep -iE 'rdma|ibverbs' | sort | head -n 20", 10)
_, gxx, _ = run_sh("g++ --version | head -n 1", 10)
_, cmake_v, _ = run_sh("cmake --version | head -n 1", 10)
_, ninja_v, _ = run_sh("ninja --version 2>/dev/null || echo ''", 10)
_, libibv, _ = run_sh("ls /usr/lib64/libibverbs* /usr/lib64/librdmacm* 2>/dev/null | head -n 10", 10)
# Check /usr/local/Ascend driver inc readability
asc_drv_inc = os.access("/usr/local/Ascend/driver/kernel/inc", os.R_OK)
# Check if dnf can see repo metadata (quick timeout)
if not (usr_ib / "verbs.h").is_file():
    rc_dnf, so_dnf, se_dnf = run_sh("dnf download --destdir=/tmp/tilexr-dnf-probe rdma-core-devel 2>&1 | tail -n 8", 40)
    dnf_rpms = sorted(os.listdir("/tmp/tilexr-dnf-probe")) if Path("/tmp/tilexr-dnf-probe").is_dir() else []
else:
    rc_dnf, so_dnf, se_dnf, dnf_rpms = 0, "skipped_usr_verbs_present", "", []

# Redact any domain names in dnf output
so_dnf = re.sub(r"https?://\S+", "<URL>", so_dnf)
se_dnf = re.sub(r"https?://\S+", "<URL>", se_dnf)

print("BPV")
print(json.dumps({
    "host": os.uname().nodename,
    "usr_verbs_h": (usr_ib / "verbs.h").is_file(),
    "usr_ib_count": len(ib_files),
    "usr_ib_sample": ib_files[:20],
    "libibverbs": libibv.splitlines(),
    "rpm_rdma": rpm_q.splitlines(),
    "cmake": cmake_v,
    "ninja": ninja_v,
    "gxx": gxx,
    "asc_drv_inc_readable": asc_drv_inc,
    "sfs_drv_view_exists": drv_view.is_dir(),
    "sfs_ibv_extend_ok": (drv_view / "include/ibv_extend.h").is_file(),
    "sfs_verbs_dir_exists": sfs_verbs.is_dir(),
    "sfs_verbs_h_exists": (sfs_verbs / "usr/include/infiniband/verbs.h").is_file(),
    "pangu_cfg_exists": cfg_json.is_file(),
    "dnf_rc": rc_dnf,
    "dnf_rpms": dnf_rpms,
    "dnf_tail": (so_dnf + " " + se_dnf).strip()[:240],
}))
print("EPV")
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(args['cfg']))}"],
        input=PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BPV\n" in so and "EPV" in so:
        sys.stdout.write(so.split("BPV\n", 1)[1].split("EPV", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[-240:])}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
