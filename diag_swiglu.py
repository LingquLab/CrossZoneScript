#!/usr/bin/env python3
"""Generic silent-SSH diagnostic for fused_swiglu import diff between worker-0 and worker-1."""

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


def _ssh_py(ssh_bin: str, key_path: str, host: str, port: int, user: str, code: str, marker: str, timeout: int = 40) -> dict:
    argv = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", f"{user}@{host}", "python3 -B -",
    ]
    p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=timeout, creationflags=NO_WIN)
    so = p.stdout.decode("utf-8", "replace").replace("\r", "")
    b, e = f"BEGIN_{marker}", f"END_{marker}"
    if b in so and e in so:
        return json.loads(so.split(b, 1)[1].split(e, 1)[0].strip())
    return {"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 250), "tail": _clean(so[-300:], 300)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        psrc = args["psrc"]
        ip1 = args["ip1"]
        wport = int(args.get("wport", 2222))
        code = (
            "import json, os, subprocess\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            "fs = (psrc / 'PanGu/ops/fusions/fused_swiglu.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "fq = (psrc / 'PanGu/models/low_precision/fusions/fused_swiglu_quant.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            # Check what registers cann_ops_nn.swiglu_group
            "hits = []\n"
            "for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
            "    t = p.read_text(encoding='utf-8', errors='replace')\n"
            "    if 'swiglu_group' in t:\n"
            "        hits.append(str(p.relative_to(psrc)))\n"
            "test_cmd = 'import sys, os; sys.path.insert(0, ' + repr(str(psrc)) + '); import PanGu.ops.fusions.fused_swiglu as f; print(\"OK\", getattr(f, \"is_950\", None))'\n"
            "w0_t = subprocess.run(['python3', '-B', '-c', test_cmd], capture_output=True, text=True, timeout=25)\n"
            "peer_sh = (\n"
            "    'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true\\n'\n"
            "    + 'python3 -B -c ' + repr(test_cmd) + '\\n'\n"
            "    + 'echo ---ENV---\\n'\n"
            "    + 'env | grep -E \"^(ASCEND|ATB|HCCL_LOGIC|MA_)\" | sort\\n'\n"
            "    + 'echo ---PIP---\\n'\n"
            "    + 'python3 -m pip list 2>/dev/null | grep -iE \"cann|ops|omni|mind|npu|torch\"\\n'\n"
            ")\n"
            "w1_t = subprocess.run(['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','" + str(wport) + "','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR','root@" + ip1 + "','bash -s'], input=peer_sh, capture_output=True, text=True, timeout=30)\n"
            "w0_pip = subprocess.run(['python3','-m','pip','list'], capture_output=True, text=True, timeout=15)\n"
            "w0_pkgs = [l for l in w0_pip.stdout.splitlines() if any(k in l.lower() for k in ('cann','ops','omni','mind','npu','torch','tilexr'))]\n"
            "w0_logic_sp = os.getenv('HCCL_LOGIC_SUPERPOD_ID')\n"
            "w0_ld_so = sorted(str(p) for p in Path('/usr/local/Ascend').rglob('*swiglu*') if 'vendors' in str(p) or 'custom' in str(p))[:10]\n"
            "w0_so_test = subprocess.run(['python3','-B','-c','import torch, torch_npu; print([x for x in dir(torch.ops) if \"cann\" in x or \"npu\" in x or \"omni\" in x]); print(os.getenv(\"LD_LIBRARY_PATH\",\"\")[:100])'.replace('os.getenv','__import__(\"os\").getenv')], capture_output=True, text=True, timeout=20)\n"
            "print('BEGIN_SW')\n"
            "print(json.dumps({\n"
            "  'fused_swiglu': '\\n'.join(fs[:55]),\n"
            "  'fused_swiglu_quant': '\\n'.join(fq[:30]),\n"
            "  'swiglu_hits': hits[:15],\n"
            "  'w0_test': (w0_t.stdout + w0_t.stderr)[-350:],\n"
            "  'w1_test': (w1_t.stdout + w1_t.stderr)[-800:],\n"
            "  'w0_pkgs': w0_pkgs,\n"
            "  'w0_logic_sp': w0_logic_sp,\n"
            "  'w0_vendor_swiglu': w0_ld_so,\n"
            "  'w0_ops': (w0_so_test.stdout + w0_so_test.stderr)[-250:],\n"
            "}, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_SW')\n"
        )
        res = {"w0": _ssh_py(ssh_bin, args["key_path"], args["entry_host"], int(args["entry_port"]), "root", code, "SW", 60)}
        if args.get("nb_port"):
            nb_code = (
                "import json, os, subprocess\n"
                "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
                "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
                "print('BEGIN_NB')\n"
                "print(json.dumps({'idle': idle, 'logic_sp': os.getenv('HCCL_LOGIC_SUPERPOD_ID'), 'sp_env': {k:v for k,v in os.environ.items() if 'POD' in k or 'SUPER' in k}}))\n"
                "print('END_NB')\n"
            )
            res["nb"] = _ssh_py(ssh_bin, args["key_path"], args["entry_host"], int(args["nb_port"]), "ma-user", nb_code, "NB", 25)
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
