#!/usr/bin/env python3
"""Read-only check of segments.py close/bundle/summary timing paths on installed 0.2.8 wheel."""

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

RPY = r'''import json
from pathlib import Path
import tilexr_straggler.segments as sg
txt = Path(sg.__file__).read_text(encoding="utf-8", errors="replace")
# Print lines around def close, def _finish_summary, time.sleep, timeout
lines = txt.splitlines()
hits = [f"{i+1}:{l}" for i, l in enumerate(lines) if any(k in l for k in ("def ", "sleep(", "timeout", "wait(", "result(", "shutdown(", "tarfile", "os.replace", "fsync"))]
print("BSG")
print(json.dumps({"len": len(lines), "hits": hits[:90]}))
print("ESG")
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
            "-o", "LogLevel=ERROR",
        ]
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B -"],
            input=RPY.encode("utf-8"), capture_output=True, timeout=25, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BSG\n" in so and "ESG" in so:
            sys.stdout.write(so.split("BSG\n", 1)[1].split("ESG", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"err": str(exc)[:160]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
