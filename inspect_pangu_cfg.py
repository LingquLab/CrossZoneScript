#!/usr/bin/env python3
"""Generic read-only PanGu config/entrypoint inspector (single silent SSH)."""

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
        "import json, subprocess\n"
        "from pathlib import Path\n"
        f"ws = Path({ws_root!r})\n"
        "psrc = ws / 'pangu-source'\n"
        "out = {}\n"
        # 1. List config/test, config/sample_4k, PanGu/entrypoints, and config/llm/3B
        "for sub in ('config/test', 'config/sample_4k', 'PanGu/entrypoints', 'config/llm/3B', 'config/llm/3BV6', 'scripts', 'tests'):\n"
        "    dp = psrc / sub\n"
        "    if dp.is_dir():\n"
        "        out[sub] = sorted(str(p.relative_to(psrc)) for p in dp.rglob('*') if p.is_file())[:40]\n"
        # 2. Read PanGu/training/training.py lines mentioning tilexr or capture_training
        "tr = psrc / 'PanGu/training/training.py'\n"
        "if tr.is_file():\n"
        "    lines = tr.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    hits = [i for i, ln in enumerate(lines) if 'tilexr' in ln.lower() or 'capture_training' in ln]\n"
        "    out['training_py_hits'] = [(i+1, '\\n'.join(lines[max(0,i-4):i+8])) for i in hits[:4]]\n"
        # 3. Check mock_data lines in arguments_data.py and gpt_dataset_provider.py
        "for rel in ('PanGu/utils/arguments/arguments_data.py', 'PanGu/data_pipeline/gpt_dataset_provider.py'):\n"
        "    p = psrc / rel\n"
        "    if p.is_file():\n"
        "        lines = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "        hits = [f'{i+1}: {ln}' for i, ln in enumerate(lines) if 'mock' in ln.lower() or 'synthetic' in ln.lower()]\n"
        "        out[rel] = hits[:20]\n"
        # 4. Read a tiny config file under config/sample_4k or config/llm/3B
        "for rel in ('config/sample_4k/model_sample_4k.yaml', 'config/llm/3B/model_3B_seq_4K.yaml', 'config/llm/3B/model_3B_seq_4K_train.yaml'):\n"
        "    p = psrc / rel\n"
        "    if p.is_file():\n"
        "        out[rel] = p.read_text(encoding='utf-8', errors='replace')[:1200]\n"
        # 5. Also grab first 2 yaml files in config/test or config/sample_4k if not matched
        "for sub in ('config/sample_4k', 'config/test'):\n"
        "    dp = psrc / sub\n"
        "    if dp.is_dir():\n"
        "        for p in sorted(dp.rglob('*.yaml'))[:2]:\n"
        "            rk = str(p.relative_to(psrc))\n"
        "            if rk not in out:\n"
        "                out[rk] = p.read_text(encoding='utf-8', errors='replace')[:1200]\n"
        # 6. Check PanGu/entrypoints/pretrain* or training entrypoint flags
        "for rel in ('PanGu/entrypoints/pretrain_gpt.py', 'PanGu/entrypoints/train.py', 'PanGu/training/main.py'):\n"
        "    p = psrc / rel\n"
        "    if p.is_file():\n"
        "        out[rel] = p.read_text(encoding='utf-8', errors='replace')[:1200]\n"
        # 7. Check git/file info for PanGu/monitor/tilexr_capture and PanGu dependencies like megatron? Check if PanGu itself has train_gpt or launch.py main
        "lp = psrc / 'launch.py'\n"
        "if lp.is_file():\n"
        "    lines = lp.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    out['launch_py_tail'] = '\\n'.join(lines[-80:])[:2200]\n"
        "    hits = [f'{i+1}: {ln}' for i, ln in enumerate(lines) if 'torchrun' in ln or 'entrypoints' in ln or 'add_argument' in ln or 'master_port' in ln.lower()]\n"
        "    out['launch_py_hits'] = hits[:25]\n"
        # 8. Check other workspaces? NO, stay inside our scope. Only check if /usr/local/Ascend/cann-9.2.2/bin/set_env.sh and existing torchrun work
        "import shutil\n"
        "out['torchrun'] = shutil.which('torchrun') or ''\n"
        "print('BEGIN_CFG_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_CFG_JSON')\n"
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
        if "BEGIN_CFG_JSON" in so and "END_CFG_JSON" in so:
            body = so.split("BEGIN_CFG_JSON", 1)[1].split("END_CFG_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
