#!/usr/bin/env python3
"""Generic silent-SSH log reader extracting first traceback and summary lines."""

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
            "-o", "LogLevel=ERROR",
            f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            "python3 -B -",
        ]
        log_path = args["log_path"]
        code = (
            "import json\n"
            "from pathlib import Path\n"
            f"p = Path({log_path!r})\n"
            "lines = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "tb_idx = next((i for i, ln in enumerate(lines) if 'Traceback (most recent call last)' in ln), -1)\n"
            "tb = '\\n'.join(lines[tb_idx:tb_idx+65]) if tb_idx >= 0 else ''\n"
            "head = '\\n'.join(lines[:40])\n"
            "err_lines = [ln for ln in lines if any(k in ln for k in ('Error:', 'Exception:', 'ValueError', 'AssertionError', 'KeyError', 'TypeError', 'RuntimeError', 'AttributeError'))][:15]\n"
            "print('BEGIN_LOG_JSON')\n"
            "print(json.dumps({'line_count': len(lines), 'tb': tb[:4000], 'err_lines': err_lines, 'head': head[:1200]}, ensure_ascii=True))\n"
            "print('END_LOG_JSON')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_LOG_JSON" in so and "END_LOG_JSON" in so:
            sys.stdout.write(so.split("BEGIN_LOG_JSON", 1)[1].split("END_LOG_JSON", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-400:], 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
