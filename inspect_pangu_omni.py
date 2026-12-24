#!/usr/bin/env python3
"""Generic read-only inspector for PanGu pretrain_omni entrypoint and exact training flags."""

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
        "po = psrc / 'PanGu/entrypoints/pretrain_omni.py'\n"
        "out['pretrain_omni'] = po.read_text(encoding='utf-8', errors='replace')[:3200] if po.is_file() else None\n"
        "lp = psrc / 'launch.py'\n"
        "if lp.is_file():\n"
        "    lines = lp.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    out['launch_1125_1185'] = '\\n'.join(f'{i+1}: {lines[i]}' for i in range(1124, min(len(lines), 1185)))\n"
        # Check exact model/train flags for GPT/LLM
        "am = psrc / 'PanGu/utils/arguments/arguments_model.py'\n"
        "if am.is_file():\n"
        "    lines = am.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    out['model_layers_flags'] = [f'{i+1}: {ln.strip()[:120]}' for i, ln in enumerate(lines) if \"'\" in ln and ('num-layers' in ln or 'norm' in ln or 'precision' in ln or 'dtype' in ln or 'bf16' in ln or 'llm' in ln or 'kv-channels' in ln or 'fused' in ln)][:25]\n"
        "at = psrc / 'PanGu/utils/arguments/arguments_train.py'\n"
        "if at.is_file():\n"
        "    lines = at.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    out['train_key_flags'] = [f'{i+1}: {ln.strip()[:120]}' for i, ln in enumerate(lines) if 'add_argument' in ln and any(k in ln for k in ('--lr', '--bf16', '--fp16', '--train-iters', '--save', '--load', '--no-save', '--no-load', '--loss-scale', '--use-deter', '--weight-decay', '--adam', '--clip-grad', '--warmup', '--model-type', '--is-omni', '--language-only', '--data-path', '--micro-batch', '--global-batch', '--disable-tilexr', '--enable-tilexr', '--compute-dtype'))][:30]\n"
        # Check how train_template.yaml maps device/bf16/lr/data
        "so = psrc / 'scripts/example/omni/start_omni.sh'\n"
        "if so.is_file():\n"
        "    out['start_omni'] = so.read_text(encoding='utf-8', errors='replace')[:1400]\n"
        # Check if PanGu/models/huggingface or GPTModel is used when running pretrain_omni
        "la = psrc / 'PanGu/data_pipeline/omni/language_only_adapter.py'\n"
        "if la.is_file():\n"
        "    out['lang_only_head'] = la.read_text(encoding='utf-8', errors='replace')[:1200]\n"
        # Quick import sanity check of PanGu.entrypoints.pretrain_omni (no NPU init)
        "p = subprocess.run(['python3', '-B', '-c', f'import sys; sys.path.insert(0, {str(psrc)!r}); import PanGu.entrypoints.pretrain_omni as m; print(\"IMPORT_OK\")'], capture_output=True, text=True, timeout=30)\n"
        "out['omni_import_rc'] = p.returncode\n"
        "out['omni_import_out'] = (p.stdout or '')[-200:]\n"
        "out['omni_import_err'] = (p.stderr or '')[-400:]\n"
        "print('BEGIN_OMNI_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_OMNI_JSON')\n"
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
        if "BEGIN_OMNI_JSON" in so and "END_OMNI_JSON" in so:
            body = so.split("BEGIN_OMNI_JSON", 1)[1].split("END_OMNI_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
