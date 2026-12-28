#!/usr/bin/env python3
"""Read rdma-devel-install.log (sanitized) and check D:\\workspace\\TileXR-build-results for cached verbs-sdk/RPM."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PY = r'''import json, os, re
from pathlib import Path

def redact(s):
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", s)
    s = re.sub(r"https?://\S+", "<URL>", s)
    return s

p = Path("/mnt/sfsturbo/tilexr-278-job31186-k_ykhiv3/rdma-devel-install.log")
txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
lines = [redact(l)[:180] for l in txt.splitlines() if l.strip()]
# Also check /mnt/sfsturbo/tilexr-278-job31186-k_ykhiv3/official-build.log for verbs hints
ob = Path("/mnt/sfsturbo/tilexr-278-job31186-k_ykhiv3/official-build.log")
ob_hits = []
if ob.is_file():
    for l in ob.read_text(encoding="utf-8", errors="replace").splitlines():
        if any(k in l.lower() for k in ("verbs", "rdma", "ibv")):
            ob_hits.append(redact(l)[:160])
print("BLG")
print(json.dumps({"rdma_log_lines": lines[:30], "rdma_log_tail": lines[-10:], "ob_hits": ob_hits[:12]}))
print("ELG")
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
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B -"],
        input=PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    rem = json.loads(so.split("BLG\n", 1)[1].split("ELG", 1)[0].strip()) if "BLG\n" in so and "ELG" in so else {"rc": r.returncode}

    # Check green dirs + whether green itself has any cached rdma-core/verbs rpm
    gh = {}
    for root in (r"D:\workspace\TileXR-build-results", r"D:\workspace\tilexr242-7a48-stage-c0dcca64", r"D:\workspace\TileXR\.worktrees\hierarchical-clock-8192-test\build\wheel025-fc303f9d-20261224", r"D:\workspace\TileXR\.worktrees\hierarchical-clock-8192-test\build\wheel028-68ae412b-storage-20261225"):
        p = Path(root)
        if p.is_dir():
            gh[root] = sorted(x.name for x in p.iterdir())[:25]
    # Also check green /usr/include/infiniband if wsl? No, check local wheel028 libtile-comm.so size vs 029
    sys.stdout.write(json.dumps({"remote": rem, "green": gh}, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
