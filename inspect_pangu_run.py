#!/usr/bin/env python3
"""Generic read-only inspector for PanGu LLM training entrypoint and tokenizer flags."""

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


def _build_remote(ws_root: str) -> str:
    return (
        "import json\n"
        "from pathlib import Path\n"
        f"ws = Path({ws_root!r})\n"
        "psrc = ws / 'pangu-source'\n"
        "out = {}\n"
        # 1. Check launch.py _build_launch_command / pretrain script path
        "lp = psrc / 'launch.py'\n"
        "if lp.is_file():\n"
        "    lines = lp.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    hits = [f'{i+1}: {ln}' for i, ln in enumerate(lines) if 'pretrain' in ln or 'torchrun' in ln or 'nproc' in ln or 'pretrain_gpt' in ln]\n"
        "    out['launch_pretrain_hits'] = hits[:30]\n"
        # 2. Check top-level PanGu/entrypoints or PanGu/training scripts
        "out['pretrain_files'] = sorted(str(p.relative_to(psrc)) for p in psrc.rglob('*pretrain*.py'))[:25]\n"
        "out['train_entry_hits'] = sorted(str(p.relative_to(psrc)) for p in psrc.rglob('train*.py') if 'test' not in str(p))[:25]\n"
        # 3. Check scripts/example/llm/farescale_gqa.sh & scripts/pre_cloud_ut.sh
        "for rel in ('scripts/example/llm/farescale_gqa.sh', 'scripts/pre_cloud_ut.sh', 'config/test/llm/GQA/model_GQA_seq_4K.yaml', 'config/test/llm/GQA/model_GQA_seq_4K_train.yaml', 'config/test/llm/GQA/model_GQA_seq_4K_device_B3_accelerate.yaml'):\n"
        "    p = psrc / rel\n"
        "    if p.is_file():\n"
        "        out[rel] = p.read_text(encoding='utf-8', errors='replace')[:1400]\n"
        # 4. Check NullTokenizer or MockGPTDataset usage
        "tok_hits = []\n"
        "for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
        "    t = p.read_text(encoding='utf-8', errors='replace')\n"
        "    if 'NullTokenizer' in t or 'null_tokenizer' in t.lower() or 'MockGPTDataset' in t:\n"
        "        tok_hits.append(str(p.relative_to(psrc)))\n"
        "out['null_tok_refs'] = tok_hits[:15]\n"
        # 5. Check PanGu/data_pipeline/gpt_dataset_provider.py snippet
        "gp = psrc / 'PanGu/data_pipeline/gpt_dataset_provider.py'\n"
        "if gp.is_file():\n"
        "    out['gpt_dataset_provider'] = gp.read_text(encoding='utf-8', errors='replace')[:1800]\n"
        # 6. Check if PanGu/utils/arguments has --tokenizer-type choices
        "for p in sorted((psrc / 'PanGu/utils/arguments').rglob('*.py')):\n"
        "    t = p.read_text(encoding='utf-8', errors='replace')\n"
        "    if 'tokenizer-type' in t or 'tokenizer_type' in t:\n"
        "        lines = t.splitlines()\n"
        "        out[str(p.relative_to(psrc))] = [f'{i+1}: {ln}' for i, ln in enumerate(lines) if 'tokenizer' in ln.lower()][:20]\n"
        # 7. Check existing tests/data tokenizers
        "td = psrc / 'tests/data'\n"
        "out['tests_data'] = sorted(str(p.relative_to(psrc)) for p in td.rglob('*') if p.is_file())[:25] if td.is_dir() else []\n"
        # 8. Check PanGu/entrypoints/pretrain_gen.py head & PanGu/training/training.py bottom
        "tr = psrc / 'PanGu/training/training.py'\n"
        "if tr.is_file():\n"
        "    lines = tr.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    out['training_py_head'] = '\\n'.join(lines[:40])\n"
        "print('BEGIN_RUN_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_RUN_JSON')\n"
    )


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
        code = _build_remote(args["ws_root"])
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        se = p.stderr.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_RUN_JSON" in so and "END_RUN_JSON" in so:
            body = so.split("BEGIN_RUN_JSON", 1)[1].split("END_RUN_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
