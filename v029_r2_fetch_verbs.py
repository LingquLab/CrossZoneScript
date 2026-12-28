#!/usr/bin/env python3
"""Check libibverbs/rpm/dnf on root job (no -l banner), download+extract+persist rdma-core-devel if available."""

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
def run(argv, t=40):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return -1, "", f"{type(exc).__name__}:{exc}"

def redact(s):
    s = re.sub(r"https?://\S+", "<URL>", s)
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", s)
    return re.sub(r"[a-z0-9.-]*\.com\b", "<HOST>", s, flags=re.I)

out = {}
_, so, _ = run(["rpm", "-qa"], 15)
out["rpm_rdma"] = sorted(l for l in so.splitlines() if any(k in l.lower() for k in ("rdma", "ibverbs", "ofed", "verbs")))[:20]
out["libibv"] = sorted(str(p) for p in Path("/usr/lib64").glob("*ibverbs*"))[:10]
out["librdmacm"] = sorted(str(p) for p in Path("/usr/lib64").glob("*rdmacm*"))[:10]
out["has_rpm2cpio"] = bool(shutil.which("rpm2cpio"))
out["has_cpio"] = bool(shutil.which("cpio"))
out["has_dnf"] = bool(shutil.which("dnf"))

# Also check /tmp/tilexr-dnf-probe or find any cached *verbs*.rpm or verbs.h in /var/cache or /opt
out["prev_probe_ls"] = sorted(os.listdir("/tmp/tilexr-dnf-probe")) if Path("/tmp/tilexr-dnf-probe").is_dir() else []
out["usr_local_verbs"] = [str(p) for p in Path("/usr/local").rglob("verbs.h")][:6] if Path("/usr/local").is_dir() else []

# Try downloading rdma-core-devel into local /tmp first
rpm_tmp = Path(cfg["tmp_rpms"])
rpm_tmp.mkdir(parents=True, exist_ok=True)
rc_dl, so_dl, se_dl = run(["dnf", "download", f"--destdir={rpm_tmp}", "rdma-core-devel"], 60)
rpms = sorted(p.name for p in rpm_tmp.glob("*.rpm"))
out["dl_rc"] = rc_dl
out["dl_rpms"] = rpms
out["dl_out"] = redact(so_dl[-300:])
out["dl_err"] = redact(se_dl[-300:])

# Also try libibverbs-devel if rdma-core-devel empty
if not rpms:
    rc_dl2, so_dl2, se_dl2 = run(["dnf", "download", f"--destdir={rpm_tmp}", "libibverbs-devel"], 45)
    rpms = sorted(p.name for p in rpm_tmp.glob("*.rpm"))
    out["dl2_rc"] = rc_dl2
    out["dl2_rpms"] = rpms
    out["dl2_err"] = redact((so_dl2 + " " + se_dl2)[-300:])

# Also check if dnf can list repos / packages
rc_rl, so_rl, se_rl = run(["dnf", "repolist", "--all"], 20)
out["repolist_rc"] = rc_rl
out["repolist"] = redact(so_rl[-260:])

# Also check HTTP proxy env keys (names only, NEVER values!)
out["proxy_env_keys"] = sorted(k for k in os.environ if "proxy" in k.lower())

# If RPM downloaded, extract cleanly into SFS deps/verbs-sdk and chown 1000:100
sfs_verbs = Path(cfg["sfs_verbs"])
if rpms and out["has_rpm2cpio"] and out["has_cpio"]:
    sfs_rpms = sfs_verbs / "rpms"
    sfs_rpms.mkdir(parents=True, exist_ok=True)
    for rn in rpms:
        shutil.copy2(rpm_tmp / rn, sfs_rpms / rn)
        ext = subprocess.run(["bash", "-c", f"cd {shlex.quote(str(sfs_verbs))} && rpm2cpio {shlex.quote(str(sfs_rpms / rn))} | cpio -idmu"], capture_output=True, text=True, timeout=30)
        out[f"ext_{rn}"] = ext.returncode
    # Chown 1000:100 so Notebooks (ma-user) own and can read/write it!
    ch = run(["chown", "-R", "1000:100", str(sfs_verbs)], 30)
    out["chown_rc"] = ch[0]
    ib_dir = sfs_verbs / "usr/include/infiniband"
    out["persisted_verbs_h"] = (ib_dir / "verbs.h").is_file()
    out["persisted_ib_files"] = sorted(os.listdir(ib_dir)) if ib_dir.is_dir() else []

# Also check /tmp/tilexr-dnf-probe cleanup? Just remove empty probe dir if ours
if Path("/tmp/tilexr-dnf-probe").is_dir() and not os.listdir("/tmp/tilexr-dnf-probe"):
    Path("/tmp/tilexr-dnf-probe").rmdir()

print("BFV")
print(json.dumps(out))
print("EFV")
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
        input=PY.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BFV\n" in so and "EFV" in so:
        sys.stdout.write(so.split("BFV\n", 1)[1].split("EFV", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[-240:])}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
