#!/usr/bin/env python3
"""Generic remote PanGu launch config and TileXR runtime loader inspector (single silent SSH)."""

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
        "import ctypes as ct, json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        f"ws = Path({ws_root!r})\n"
        "psrc = ws / 'pangu-source'\n"
        "out = {}\n"
        # 1. Inspect tilexr_capture.py completely + launch.py head + README hits
        "tc = psrc / 'PanGu/monitor/tilexr_capture.py'\n"
        "out['tilexr_capture'] = tc.read_text(encoding='utf-8', errors='replace') if tc.is_file() else None\n"
        "lp = psrc / 'launch.py'\n"
        "out['launch_py'] = lp.read_text(encoding='utf-8', errors='replace')[:2500] if lp.is_file() else None\n"
        # 2. List scripts/, tools/, tests/ matching tilexr/straggler/mock/dummy/6l/tiny/smoke
        "hits = []\n"
        "for d in ('scripts', 'tools', 'tests', 'config', 'docs'):\n"
        "    dp = psrc / d\n"
        "    if dp.is_dir():\n"
        "        for p in sorted(dp.rglob('*')):\n"
        "            if p.is_file():\n"
        "                n = str(p.relative_to(psrc)).lower()\n"
        "                if any(k in n for k in ('tilexr', 'straggler', 'smoke', 'dummy', 'tiny', 'mock', 'hccl', 'pretrain', 'train_template', '6l', 'mini')):\n"
        "                    hits.append(str(p.relative_to(psrc)))\n"
        "out['matching_files'] = hits[:80]\n"
        # 3. Grep for step_begin_callback and capture_training inside PanGu/
        "cb_hits = []\n"
        "for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
        "    txt = p.read_text(encoding='utf-8', errors='replace')\n"
        "    if 'tilexr' in txt.lower() or 'step_begin_callback' in txt:\n"
        "        cb_hits.append(str(p.relative_to(psrc)))\n"
        "out['pangu_tilexr_refs'] = cb_hits[:30]\n"
        # 4. Check trainer / megatron / mock data flags in PanGu/training
        "p_dirs = sorted(p.name for p in (psrc / 'PanGu').iterdir()) if (psrc / 'PanGu').is_dir() else []\n"
        "out['pangu_subdirs'] = p_dirs\n"
        "cfg_dirs = sorted(p.name for p in (psrc / 'config').iterdir()) if (psrc / 'config').is_dir() else []\n"
        "out['config_subdirs'] = cfg_dirs\n"
        # 5. Check LLM configs available
        "llm_dirs = sorted(str(p.relative_to(psrc)) for p in (psrc / 'config/llm').iterdir()) if (psrc / 'config/llm').is_dir() else []\n"
        "out['llm_configs'] = llm_dirs[:30]\n"
        # 6. Check if mock/synthetic data is supported in launch.py / args
        "p_arg = psrc / 'PanGu/training/arguments'\n"
        "mock_refs = []\n"
        "if (psrc / 'PanGu').is_dir():\n"
        "    for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
        "        t = p.read_text(encoding='utf-8', errors='replace')\n"
        "        if 'mock_data' in t or 'mock-data' in t or 'synthetic' in t:\n"
        "            mock_refs.append(str(p.relative_to(psrc)))\n"
        "out['mock_data_refs'] = mock_refs[:20]\n"
        # 7. Check existing PanGu test datasets or configs on parent NFS dirs (read-only)
        "sfs_ls = []\n"
        "for d in ('/mnt/sfsturbo/tilexr/shared', '/mnt/sfsturbo/tilexr/workspaces', '/home/ma-user/work'):\n"
        "    dp = Path(d)\n"
        "    if dp.is_dir():\n"
        "        sfs_ls.append({d: sorted(x.name for x in dp.iterdir())[:30]})\n"
        "out['sfs_ls'] = sfs_ls\n"
        # 8. Check runtime dlopen of all 4 bundled .so files via RTLD_NOW in Python
        "import tilexr_straggler\n"
        "from tilexr_straggler._libs import lib_dir, probe_lib_path\n"
        "ld = lib_dir()\n"
        "dl = {}\n"
        "for name in ('libtile-comm.so', 'libtilexr-diagnostics.so', 'libtilexr-clock.so', 'libtilexr_hccl_probe.so'):\n"
        "    try:\n"
        "        ct.CDLL(str(ld / name), mode=ct.RTLD_GLOBAL)\n"
        "        dl[name] = 'OK'\n"
        "    except Exception as e:\n"
        "        dl[name] = str(e)[:200]\n"
        "out['dlopen_global'] = dl\n"
        "out['probe_lib'] = str(probe_lib_path())\n"
        # 9. Check PanGu editable/import dependencies (e.g. megatron, transformers, einops, etc.)
        "deps = {}\n"
        "for mod in ('torch', 'torch_npu', 'numpy', 'yaml', 'transformers', 'einops', 'sentencepiece', 'scipy', 'mindspeed', 'megatron'):\n"
        "    try:\n"
        "        m = __import__(mod)\n"
        "        deps[mod] = getattr(m, '__version__', 'ok')\n"
        "    except Exception as e:\n"
        "        deps[mod] = f'ERR:{type(e).__name__}'\n"
        "out['deps'] = deps\n"
        "out['env_ascend'] = {k: os.getenv(k) for k in ('ASCEND_HOME_PATH', 'ASCEND_TOOLKIT_HOME', 'LD_LIBRARY_PATH', 'RANK_TABLE_FILE')}\n"
        "out['cann_env_exists'] = Path('/usr/local/Ascend/ascend-toolkit/set_env.sh').is_file()\n"
        "print('BEGIN_INSP_JSON')\n"
        "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
        "print('END_INSP_JSON')\n"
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
        if "BEGIN_INSP_JSON" in so and "END_INSP_JSON" in so:
            body = so.split("BEGIN_INSP_JSON", 1)[1].split("END_INSP_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 400), "tail": _clean(so[-500:], 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
