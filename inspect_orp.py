#!/usr/bin/env python3
"""Generic silent-SSH inspector for OfflineReadingProcessor and bin sort key."""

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


def _clean(text: object, limit: int = 800) -> str:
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
        argv = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}", "python3 -B -",
        ]
        psrc = args["psrc"]
        code = (
            "import json\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            "out = {}\n"
            "od = (psrc / 'PanGu/data_pipeline/omni_dataset_provider.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "sk = [i for i, l in enumerate(od) if 'def _offline_bin_sort_key_from_args' in l]\n"
            "out['sort_key'] = '\\n'.join(od[sk[0]:sk[0]+20]) if sk else ''\n"
            "out['omni_258_340'] = '\\n'.join(f'{i+1}: {od[i]}' for i in range(257, min(len(od), 340)))\n"
            "for p in sorted((psrc / 'PanGu/data_pipeline').rglob('*.py')):\n"
            "    t = p.read_text(encoding='utf-8', errors='replace')\n"
            "    if 'class OfflineReadingProcessor' in t:\n"
            "        ls = t.splitlines()\n"
            "        hi = next(i for i, l in enumerate(ls) if 'class OfflineReadingProcessor' in l)\n"
            "        out['orp_file'] = str(p.relative_to(psrc))\n"
            "        out['orp_snip'] = '\\n'.join(f'{i+1}: {ls[i]}' for i in range(hi, min(len(ls), hi+55)))\n"
            "        break\n"
            # Check also if tests/data or omni test shows sample offline bin
            "for p in sorted((psrc / 'tests').rglob('*.py')):\n"
            "    t = p.read_text(encoding='utf-8', errors='replace')\n"
            "    if 'OfflineReadingProcessor' in t or 'offline_reading' in t:\n"
            "        out.setdefault('orp_tests', []).append(str(p.relative_to(psrc)))\n"
            "print('BEGIN_ORP')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_ORP')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_ORP" in so and "END_ORP" in so:
            sys.stdout.write(so.split("BEGIN_ORP", 1)[1].split("END_ORP", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
