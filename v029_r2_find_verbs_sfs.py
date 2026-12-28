#!/usr/bin/env python3
"""Read-only check on green caches and root job /mnt/sfsturbo/tilexr (plus find verbs.h in /mnt/sfsturbo/tilexr? bounded!)."""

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
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE = r'''import json, os, subprocess
from pathlib import Path

def safe_ls(p):
    try:
        return sorted(os.listdir(p))[:40]
    except OSError:
        return []

out = {
    "sfs_tilexr": safe_ls("/mnt/sfsturbo/tilexr"),
    "sfs_shared": safe_ls("/mnt/sfsturbo/tilexr/shared"),
    "sfs_shared_pkgs": safe_ls("/mnt/sfsturbo/tilexr/shared/pkgs"),
    "sfs_workspaces": safe_ls("/mnt/sfsturbo/tilexr/workspaces"),
}
# Check each workspace top-level for deps/verbs/rdma/rpm (read-only)
ws_hits = {}
for ws in out["sfs_workspaces"]:
    p = Path("/mnt/sfsturbo/tilexr/workspaces") / ws
    if p.is_dir():
        subs = safe_ls(p)
        ws_hits[ws] = subs
        for s in subs:
            if any(k in s.lower() for k in ("dep", "verb", "rdma", "sdk", "rpm", "pkg", "build", "dist", "cache")):
                ws_hits[f"{ws}/{s}"] = safe_ls(p / s)
out["ws_hits"] = ws_hits
# Also check /mnt/sfsturbo/tilexr-278-job31186-k_ykhiv3 (our earlier uid=0 dir)
out["job31186"] = safe_ls("/mnt/sfsturbo/tilexr-278-job31186-k_ykhiv3")
# Check /usr/lib64 or /usr/include for rdma/verbs via bounded find
r = subprocess.run(["bash", "-c", "find /mnt/sfsturbo/tilexr -maxdepth 5 \\( -name 'runs' -o -name 'capture' -o -name 'pangu-source' \\) -prune -o \\( -name 'verbs.h' -o -name '*rdma-core*.rpm' -o -name '*verbs*.rpm' \\) -print 2>/dev/null | head -n 20"], capture_output=True, text=True, timeout=25)
out["find_hits"] = (r.stdout or "").strip().splitlines()
# Also check if /mnt/sfsturbo/tilexr/deps or /root has anything
out["root_ls"] = safe_ls("/root")
print("BST")
print(json.dumps(out))
print("EST")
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
        input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    rem = json.loads(so.split("BST\n", 1)[1].split("EST", 1)[0].strip()) if "BST\n" in so and "EST" in so else {"rc": r.returncode}

    # Check green D:\workspace and Downloads for rdma-core / verbs rpm (read-only)
    ghits = {}
    for root in (r"D:\workspace", r"D:\workspace\TileXR", r"D:\tmp"):
        p = Path(root)
        if p.is_dir():
            ghits[root] = sorted(x.name for x in p.iterdir() if any(k in x.name.lower() for k in ("rdma", "verb", "rpm", "ibv", "sdk", "tilexr")))[:25]
    # Check green wheel028/026/025 archives for anything? No, just D:\workspace\TileXR\deps or build
    # Also check green Downloads/Desktop? No, stick to D:\workspace and C:\Users\<user> only if asked — check D:\workspace\TileXR\.kilo or third_party
    tp = Path(r"D:\workspace\TileXR\third_party")
    if tp.is_dir():
        ghits["third_party"] = sorted(x.name for x in tp.iterdir())[:25]
    sys.stdout.write(json.dumps({"remote": rem, "green": ghits}, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
