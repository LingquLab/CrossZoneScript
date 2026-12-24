#!/usr/bin/env python3
"""Generic silent-SSH inspector for OfflineReadingDataset binary format."""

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
            "omni_dir = psrc / 'PanGu/data_pipeline/omni'\n"
            "ds = (omni_dir / 'dataset.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "def find_cls(lines, name, span=70, limit=3000):\n"
            "    idx = [i for i, l in enumerate(lines) if f'class {name}' in l]\n"
            "    if not idx: return ''\n"
            "    i0 = idx[0]\n"
            "    return '\\n'.join(f'{i+1}: {lines[i]}' for i in range(i0, min(len(lines), i0+span)))[:limit]\n"
            "mixin_hits = []\n"
            "bin_hits = []\n"
            "for p in sorted(omni_dir.rglob('*.py')):\n"
            "    rel = str(p.relative_to(psrc))\n"
            "    ls = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "    for i, l in enumerate(ls):\n"
            "        if 'class OfflineDatasetMixin' in l or 'class OfflineReadingProcessor' in l or 'def read_modal_entries' in l:\n"
            "            mixin_hits.append(f'{rel}:{i+1}: {l}')\n"
            "        if any(k in l for k in ('offline_bin_file_cache', 'meta_file_path', 'def load_bin', '.bin', 'struct.', 'pickle.load', 'pickle.dump', 'np.fromfile')):\n"
            "            bin_hits.append(f'{rel}:{i+1}: {l.strip()[:120]}')\n"
            "out = {\n"
            "  'mixin_hits': mixin_hits[:20],\n"
            "  'bin_hits': bin_hits[:45],\n"
            "  'ds_1520_1630': '\\n'.join(f'{i+1}: {ds[i]}' for i in range(1519, min(len(ds), 1630)))[:3500],\n"
            "  'omd_snip': find_cls(ds, 'OfflineMakingDataset', 55, 2200),\n"
            "  'mixin_snip': find_cls(ds, 'OfflineDatasetMixin', 90, 3200),\n"
            "}\n"
            "pr = omni_dir / 'offline_dataset.py'\n"
            "if pr.is_file():\n"
            "    pls = pr.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "    out['offline_py_head'] = '\\n'.join(f'{i+1}: {pls[i]}' for i in range(min(len(pls), 100)))[:3500]\n"
            "for p in sorted(omni_dir.rglob('*.py')):\n"
            "    if p.name != 'dataset.py':\n"
            "        ls = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "        if any('class OfflineDatasetMixin' in l for l in ls):\n"
            "            out['mixin_file'] = str(p.relative_to(psrc))\n"
            "            out['mixin_snip'] = find_cls(ls, 'OfflineDatasetMixin', 100, 3500)\n"
            "print('BEGIN_O2')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_O2')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_O2" in so and "END_O2" in so:
            sys.stdout.write(so.split("BEGIN_O2", 1)[1].split("END_O2", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
