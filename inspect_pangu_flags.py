#!/usr/bin/env python3
"""Generic read-only inspector for PanGu pretrain_gen CLI flags and NullTokenizer."""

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
        "import json, subprocess, sys\n"
        "from pathlib import Path\n"
        f"ws = Path({ws_root!r})\n"
        "psrc = ws / 'pangu-source'\n"
        "out = {}\n"
        "pg = psrc / 'PanGu/entrypoints/pretrain_gen.py'\n"
        "out['pretrain_gen_head'] = pg.read_text(encoding='utf-8', errors='replace')[:2200] if pg.is_file() else None\n"
        # Check NullTokenizer implementation
        "tk = psrc / 'PanGu/data_pipeline/tokenizer/tokenizer.py'\n"
        "if tk.is_file():\n"
        "    lines = tk.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "    hits = [i for i, ln in enumerate(lines) if 'NullTokenizer' in ln]\n"
        "    out['null_tok'] = '\\n'.join(lines[max(0, hits[0]-2):hits[0]+35]) if hits else None\n"
        # Check PanGu/utils/arguments/*.py for required flags or vocab-size / norm / rotary / bf16 / lr / train-iters
        "arg_files = sorted(str(p.relative_to(psrc)) for p in (psrc / 'PanGu/utils/arguments').glob('*.py'))\n"
        "out['arg_files'] = arg_files\n"
        "key_flags = {}\n"
        "for rel in arg_files:\n"
        "    txt = (psrc / rel).read_text(encoding='utf-8', errors='replace')\n"
        "    for line in txt.splitlines():\n"
        "        for fl in ('--vocab-size', '--padded-vocab-size', '--num-layers', '--hidden-size', '--num-attention-heads', '--ffn-hidden-size', '--seq-length', '--max-position-embeddings', '--micro-batch-size', '--global-batch-size', '--train-iters', '--bf16', '--fp16', '--lr ', '--min-lr', '--lr-decay-style', '--optimizer', '--mock-data', '--distributed-backend', '--use-mcore-models', '--transformer-impl', '--swiglu', '--normalization', '--position-embedding-type', '--disable-gloo-group', '--group-query-attention', '--num-query-groups', '--enable-tilexr', '--use-distributed-optimizer', '--seed', '--loss-scale', '--use-legacy-models', '--split', '--data-impl', '--no-load-optim', '--save-interval', '--eval-interval', '--eval-iters', '--log-interval', '--tensor-model-parallel-size', '--pipeline-model-parallel-size', '--sequence-parallel', '--overlap-grad-reduce', '--overlap-param-gather'):\n"
        "            if fl in line and 'add_argument' in line:\n"
        "                key_flags[fl.strip()] = line.strip()[:140]\n"
        "out['key_flags'] = key_flags\n"
        # Also check exact pretrain_gen --help exit/output quickly? Skip heavy torch_npu import, read train_template or model_3B_seq_4K_device_B2_accelerate.yaml
        "for rel in ('PanGu/utils/arguments/arguments_train.py', 'PanGu/utils/arguments/arguments_model.py'):\n"
        "    p = psrc / rel\n"
        "    if p.is_file():\n"
        "        lines = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
        "        out[rel + '_tail'] = '\\n'.join(ln for ln in lines if 'required=True' in ln or 'tilexr' in ln.lower())[:900]\n"
        # Check if PanGu uses MindSpeed/torch_npu patch on import
        "p_ad = sorted(str(p.relative_to(psrc)) for p in (psrc / 'PanGu/adaptor').glob('*.py')) if (psrc / 'PanGu/adaptor').is_dir() else []\n"
        "out['adaptor'] = p_ad[:20]\n"
        "print('BEGIN_FLG_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_FLG_JSON')\n"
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
        if "BEGIN_FLG_JSON" in so and "END_FLG_JSON" in so:
            body = so.split("BEGIN_FLG_JSON", 1)[1].split("END_FLG_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
