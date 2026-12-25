#!/usr/bin/env python3
"""Generic fast non-recursive OBS layout locator for capture artifacts."""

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

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FIND_PY = r'''import json, re, sys
import moxing as mox

uris = json.loads(sys.argv[1])
out = {}
for label, u in uris.items():
    u2 = u.rstrip("/") + "/"
    try:
        items = sorted(mox.file.list_directory(u2, recursive=False))
        out[label] = {"count": len(items), "sample_head": items[:25], "sample_tail": items[-15:] if len(items) > 25 else []}
    except Exception as exc:
        out[label] = {"err": str(exc)[:200]}

# Check if any capture/tilexr/hccl/rank files appear 1-2 levels under parent or modelarts-job dir
# Also inspect mox.file obs client helper for fast size listing
out["mox_obs_attrs"] = [a for a in dir(mox.file) if "obs" in a.lower() or "client" in a.lower()][:20]
try:
    from moxing.framework.file import file_io
    out["fio_obs_attrs"] = [a for a in dir(file_io) if "obs" in a.lower() or "client" in a.lower() or "list" in a.lower()][:20]
except Exception as exc:
    out["fio_err"] = str(exc)[:120]

# Search exact URI for hccl_probe / clock.json / manifest.json / batch0 inside r3/log/modelarts-job-... (if present)
# Also check r3/ top-level dirs
print("BFIND")
print(json.dumps(out))
print("EFIND")
'''


def _clean(text: object, limit: int = 500) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        mox_py = args["mox_py"]
        uj = json.dumps(args["uris"], ensure_ascii=True)
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "LogLevel=ERROR", f"{args['entry_user']}@{args['entry_host']}",
            f"{mox_py} -B - '{uj}'",
        ]
        r = subprocess.run(cmd, input=FIND_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BFIND\n" in so and "EFIND" in so:
            sys.stdout.write(so.split("BFIND\n", 1)[1].split("EFIND", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
