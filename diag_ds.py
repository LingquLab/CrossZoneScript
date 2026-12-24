#!/usr/bin/env python3
"""Generic silent-SSH inspector for dataset provider traceback and secondary node readiness."""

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


def _ssh_py(ssh_bin, key, host, port, user, code, marker, timeout=40):
    argv = [
        ssh_bin, "-F", "none", "-T", "-i", key, "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", f"{user}@{host}", "python3 -B -",
    ]
    p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=timeout, creationflags=NO_WIN)
    so = p.stdout.decode("utf-8", "replace").replace("\r", "")
    b, e = f"BEGIN_{marker}", f"END_{marker}"
    if b in so and e in so:
        return json.loads(so.split(b, 1)[1].split(e, 1)[0].strip())
    return {"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 250)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        log_path = args["log_path"]
        psrc = args["psrc"]
        code = (
            "import json\n"
            "from pathlib import Path\n"
            f"lines = Path({log_path!r}).read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "hit = next((i for i, l in enumerate(lines) if 'TypeError' in l and '[rank7]:' in l), -1)\n"
            "tb_tail = '\\n'.join(lines[max(0, hit-25):hit+3]) if hit >= 0 else ''\n"
            f"od = Path({psrc!r}) / 'PanGu/data_pipeline/omni_dataset_provider.py'\n"
            "od_lines = od.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "m = [i for i, l in enumerate(od_lines) if 'mock' in l.lower() or 'def train_valid_test_datasets_provider' in l]\n"
            "od_snip = '\\n'.join(f'{i+1}: {od_lines[i]}' for i in range(max(0, m[0]-1), min(len(od_lines), m[0]+55))) if m else ''\n"
            f"gp = Path({psrc!r}) / 'PanGu/data_pipeline/gpt_dataset_provider.py'\n"
            "gp_lines = gp.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "gm = [i for i, l in enumerate(gp_lines) if 'def _core_gpt_dataset_config_from_args' in l]\n"
            "gp_snip = '\\n'.join(f'{i+1}: {gp_lines[i]}' for i in range(gm[0], min(len(gp_lines), gm[0]+30))) if gm else ''\n"
            "print('BEGIN_DS')\n"
            "print(json.dumps({'tb_tail': tb_tail[:2500], 'omni_snip': od_snip[:2500], 'gpt_snip': gp_snip[:1200]}, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_DS')\n"
        )
        res = {"ds": _ssh_py(ssh_bin, args["key_path"], args["entry_host"], int(args["entry_port"]), "root", code, "DS", 35)}
        if args.get("nb_port"):
            nb_code = (
                "import json, subprocess\n"
                "from pathlib import Path\n"
                "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
                "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
                "c = subprocess.run(['bash','-c','ls -d /usr/local/Ascend/cann-* 2>/dev/null'], capture_output=True, text=True).stdout.strip()\n"
                "print('BEGIN_NB')\n"
                "print(json.dumps({'idle': idle, 'cann': c}))\n"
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
