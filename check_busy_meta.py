#!/usr/bin/env python3
"""Read-only check of NPU busy process runtime/state (no cmdline/env/secrets) and idle summary."""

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

REMOTE_PY = r'''import json, os, re, subprocess
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
pids = sorted({int(m.group(1)) for l in smi.splitlines() if (m := re.search(r"^\|\s*\d+\s+\|\s*(\d+)\s+\|", l.strip())) and "Process id" not in l})
meta = []
if pids:
    p = subprocess.run(["ps", "-p", ",".join(str(x) for x in pids), "-o", "pid=,ppid=,user=,etime=,pcpu=,stat=,comm="], capture_output=True, text=True, timeout=10)
    meta = [l.strip() for l in (p.stdout or "").splitlines() if l.strip()]
util = [l.strip()[:96] for l in smi.splitlines() if "OK" in l or "No running" in l or (l.strip().startswith("|") and re.search(r"\d+\s*/\s*\d+", l))][:16]
print("BM")
print(json.dumps({"host": os.uname().nodename, "idle": idle, "pids": pids, "ps": meta, "smi_lines": util}))
print("EM")
'''


def _clean(t: object, lim: int = 240) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", "python3 -B -"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BM\n" in so and "EM" in so:
        sys.stdout.write(so.split("BM\n", 1)[1].split("EM", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace")), "tail": _clean(so[-200:])}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
