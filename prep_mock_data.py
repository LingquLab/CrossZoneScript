#!/usr/bin/env python3
"""Generic silent-SSH script to inspect exact offline metadata keys and generate synthetic .bin/.idx/.pkl dataset."""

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
        n_samples = int(args.get("n_samples", 4096))
        seq_len = int(args.get("seq_len", 1024))
        vocab = int(args.get("vocab", 32000))
        build_flag = bool(args.get("build", True))
        code = (
            "import json, os, pickle, sys\n"
            "from pathlib import Path\n"
            "import numpy as np\n"
            f"psrc = Path({psrc!r})\n"
            f"data_dir = Path({data_dir!r})\n"
            f"n_samples = {n_samples}\n"
            f"seq_len = {seq_len}\n"
            f"vocab = {vocab}\n"
            f"build_flag = {build_flag!r}\n"
            "def snip(rel, a, b, lim=2200):\n"
            "    ls = (psrc / rel).read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "    return '\\n'.join(f'{i+1}: {ls[i]}' for i in range(a-1, min(len(ls), b)))[:lim]\n"
            "po = (psrc / 'PanGu/entrypoints/pretrain_omni.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "gb = [i for i, l in enumerate(po) if l.startswith('def get_batch(')]\n"
            "om_ut = (psrc / 'PanGu/data_pipeline/omni/utils.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "bi = [i for i, l in enumerate(om_ut) if 'def build_dataset_index_and_sample_index' in l]\n"
            "cu = (psrc / 'PanGu/data_pipeline/core/utils.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "wb = [i for i, l in enumerate(cu) if 'def walk_bin_files_and_broadcast' in l]\n"
            "ds = (psrc / 'PanGu/data_pipeline/omni/dataset.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "out = {\n"
            "  'ds_945_985': snip('PanGu/data_pipeline/omni/dataset.py', 945, 985, 1800),\n"
            "  'ds_1665_1725': snip('PanGu/data_pipeline/omni/dataset.py', 1665, 1725, 2200),\n"
            "  'gb_snip': '\\n'.join(f'{i+1}: {po[i]}' for i in range(gb[0], min(len(po), gb[0]+75)))[:2500] if gb else '',\n"
            "  'bi_snip': '\\n'.join(f'{i+1}: {om_ut[i]}' for i in range(bi[0], min(len(om_ut), bi[0]+35)))[:1400] if bi else '',\n"
            "  'wb_snip': '\\n'.join(f'{i+1}: {cu[i]}' for i in range(wb[0], min(len(cu), wb[0]+35)))[:1400] if wb else '',\n"
            "}\n"
            "if build_flag:\n"
            "    try:\n"
            "        sys.path.insert(0, str(psrc))\n"
            "        import torch\n"
            "        from PanGu.data_pipeline.core.indexed_dataset import IndexedDataset, IndexedDatasetBuilder, get_bin_path, get_idx_path\n"
            "        from PanGu.data_pipeline.omni.utils import OmniDatasetUtilities\n"
            "        data_dir.mkdir(parents=True, exist_ok=True)\n"
            "        for old in list(data_dir.iterdir()):\n"
            "            if old.is_file() and old.name.startswith('data_rank_0_step_0'):\n"
            "                old.unlink()\n"
            "        prefix = str(data_dir / 'data_rank_0_step_0')\n"
            "        bin_path = get_bin_path(prefix)\n"
            "        idx_path = get_idx_path(prefix)\n"
            "        pkl_path = prefix + '.pkl'\n"
            "        off_path = prefix + '_offset.json'\n"
            "        rng = np.random.default_rng(20261224)\n"
            "        builder = IndexedDatasetBuilder(bin_path, dtype=np.int32, multimodal=False)\n"
            "        offsets = []\n"
            "        with open(pkl_path, 'wb') as mf:\n"
            "            for _ in range(n_samples):\n"
            "                ids = rng.integers(1, vocab, size=(seq_len,), dtype=np.int32)\n"
            "                mask = np.ones((seq_len,), dtype=np.int32)\n"
            "                offsets.append(mf.tell())\n"
            "                pickle.dump({}, mf)\n"
            "                builder.add_item(torch.from_numpy(np.stack([ids, mask], axis=0)))\n"
            "                builder.end_document()\n"
            "        builder.finalize(idx_path)\n"
            "        Path(off_path).write_text(json.dumps(offsets), encoding='utf-8')\n"
            "        flist = [prefix]\n"
            "        mp, mo = OmniDatasetUtilities.load_offline_pkl_info(flist)\n"
            "        ds_idx = IndexedDataset(path_prefix=prefix, mmap=True)\n"
            "        item0 = ds_idx[0]\n"
            "        out['built'] = {\n"
            "            'prefix': prefix,\n"
            "            'files': sorted(f.name for f in data_dir.iterdir()),\n"
            "            'sizes': {f.name: f.stat().st_size for f in sorted(data_dir.iterdir()) if f.is_file()},\n"
            "            'offsets_len': len(mo[0]),\n"
            "            'ds_len': len(ds_idx),\n"
            "            'item0_len': int(len(item0)),\n"
            "            'item0_head': [int(x) for x in item0[:5]],\n"
            "        }\n"
            "    except Exception:\n"
            "        import traceback\n"
            "        out['build_err'] = traceback.format_exc()[-1500:]\n"
            "print('BEGIN_PM')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_PM')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_PM" in so and "END_PM" in so:
            sys.stdout.write(so.split("BEGIN_PM", 1)[1].split("END_PM", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 600), "out": _clean(so, 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
