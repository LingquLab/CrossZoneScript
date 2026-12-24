#!/usr/bin/env python3
"""Generic silent-SSH inspector for exact offline .bin/.idx/.pkl writer & reader schema."""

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
            "def snip(rel, a, b, lim=2600):\n"
            "    ls = (psrc / rel).read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "    return '\\n'.join(f'{i+1}: {ls[i]}' for i in range(a-1, min(len(ls), b)))[:lim]\n"
            "ix = (psrc / 'PanGu/data_pipeline/core/indexed_dataset.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "ix_hits = [f'{i+1}: {l}' for i, l in enumerate(ix) if any(k in l for k in ('class IndexedDataset', 'class MMapIndexedDatasetBuilder', 'def __init__(', 'def add_item', 'def add_doc', 'def finalize', 'def end_document'))][:25]\n"
            "out = {\n"
            "  'ds_905_965': snip('PanGu/data_pipeline/omni/dataset.py', 905, 965, 2500),\n"
            "  'ds_1570_1635': snip('PanGu/data_pipeline/omni/dataset.py', 1570, 1635, 2500),\n"
            "  'utils_900_955': snip('PanGu/data_pipeline/omni/utils.py', 900, 955, 2200),\n"
            "  'orp_850_910': snip('PanGu/data_pipeline/omni/processor/multimodal_processor.py', 850, 910, 2200),\n"
            "  'idx_hits': ix_hits,\n"
            "  'ds_1570_getitem': snip('PanGu/data_pipeline/omni/dataset.py', 1635, 1690, 1800),\n"
            "}\n"
            "print('BEGIN_O3')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_O3')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_O3" in so and "END_O3" in so:
            sys.stdout.write(so.split("BEGIN_O3", 1)[1].split("END_O3", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
