#!/usr/bin/env python3
"""Read exact v0.2.8 env vars, trigger schema, and segment/node_summary layouts from installed package."""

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

RPY = r'''import json, re
from pathlib import Path
import tilexr_straggler as t
pd = Path(t.__file__).parent
out = {}
for fn in ("training.py", "segments.py", "dynamic_control.py", "cli.py"):
    p = pd / fn
    txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    out[fn + "_envs"] = sorted(set(re.findall(r"TILEXR_[A-Z0-9_]+", txt)))
    if fn == "dynamic_control.py":
        idx = txt.find("set_sampling")
        out["dc_set_sampling"] = txt[max(0, idx - 60):idx + 1600]
        idx2 = txt.find("def _validate")
        if idx2 < 0:
            idx2 = txt.find("def parse")
        if idx2 >= 0:
            out["dc_validate"] = txt[idx2:idx2 + 1200]
    if fn == "segments.py":
        out["seg_tail"] = txt[max(0, len(txt) - 2400):]
    if fn == "training.py":
        idx = txt.find("last_segment")
        if idx < 0: idx = txt.find("segment")
        out["trn_snip"] = txt[max(0, idx - 200):idx + 2000]
        idx_e = txt.find("TILEXR_HCCL_PROBE_EVERY")
        if idx_e >= 0:
            out["trn_every_snip"] = txt[max(0, idx_e - 80):idx_e + 400]
print("BAPI")
print(json.dumps(out))
print("EAPI")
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
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "LogLevel=ERROR",
        ]
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B -"],
            input=RPY.encode("utf-8"), capture_output=True, timeout=30, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BAPI\n" in so and "EAPI" in so:
            sys.stdout.write(so.split("BAPI\n", 1)[1].split("EAPI", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": r.stderr.decode("utf-8", "replace")[:300]}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": str(exc)[:200]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
