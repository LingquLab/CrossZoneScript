#!/usr/bin/env python3
"""Generic silent-SSH synthetic PanGu dataset builder (uses repo's own indexed_dataset or checks omni loader)."""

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
        data_dir = args["data_dir"]
        code = (
            "import json, sys\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            f"ddir = Path({data_dir!r})\n"
            "ddir.mkdir(parents=True, exist_ok=True)\n"
            "od = (psrc / 'PanGu/data_pipeline/omni_dataset_provider.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "out = {'omni_180_260': '\\n'.join(f'{i+1}: {od[i]}' for i in range(179, min(len(od), 260)))}\n"
            # Also find indexed_dataset / MMapIndexedDatasetBuilder or pre_cloud_ut_data
            "builders = sorted(str(p.relative_to(psrc)) for p in (psrc / 'PanGu/data_pipeline').rglob('*.py') if 'indexed' in p.name.lower() or 'mock' in p.name.lower() or 'offline' in p.name.lower())\n"
            "out['builders'] = builders[:20]\n"
            # Check if arguments_data has --no-offline-dataset or --training-modality
            "ad = (psrc / 'PanGu/utils/arguments/arguments_data.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "out['offline_args'] = [f'{i+1}: {l.strip()[:120]}' for i, l in enumerate(ad) if 'offline-dataset' in l or 'offline_dataset' in l or 'training-modality' in l or 'mock-data' in l][:20]\n"
            "ut = psrc / 'scripts/pre_cloud_ut_data.py'\n"
            "if ut.is_file():\n"
            "    out['ut_data_head'] = ut.read_text(encoding='utf-8', errors='replace')[:800]\n"
            "print('BEGIN_MD')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_MD')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_MD" in so and "END_MD" in so:
            sys.stdout.write(so.split("BEGIN_MD", 1)[1].split("END_MD", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
