#!/usr/bin/env python3
"""Generic silent-SSH inspector for _NullTokenizer attributes required by Megatron/GPTFromMRDataset."""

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
        log_path = args["log_path"]
        code = (
            "import json\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            f"txt = Path({log_path!r}).read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "tb = [l[:180] for l in txt if 'unique_identifiers' in l or 'megatron_dataset' in l or 'gpt_from_mr' in l or 'language_only' in l or 'blended_megatron' in l][-25:]\n"
            "nt_hits = []\n"
            "nt_cls = ''\n"
            "for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
            "    s = p.read_text(encoding='utf-8', errors='replace')\n"
            "    if 'class _NullTokenizer' in s:\n"
            "        ls = s.splitlines()\n"
            "        for i, l in enumerate(ls):\n"
            "            if 'class _NullTokenizer' in l:\n"
            "                nt_cls = f'{p.relative_to(psrc)}:{i+1}\\n' + '\\n'.join(f'{j+1}: {ls[j]}' for j in range(i, min(len(ls), i+65)))[:2500]\n"
            "                break\n"
            "    if 'tokenizer.' in s and ('data_pipeline' in str(p)):\n"
            "        for i, l in enumerate(s.splitlines()):\n"
            "            if 'unique_identifiers' in l or 'tokenizer.eod' in l or 'tokenizer.pad' in l or 'tokenizer.bos' in l or 'tokenizer.eos' in l:\n"
            "                nt_hits.append(f'{p.relative_to(psrc)}:{i+1}: {l.strip()[:120]}')\n"
            "print('BEGIN_NT')\n"
            "print(json.dumps({'tb': tb, 'nt_cls': nt_cls, 'nt_hits': nt_hits[:25]}, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_NT')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_NT" in so and "END_NT" in so:
            sys.stdout.write(so.split("BEGIN_NT", 1)[1].split("END_NT", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
