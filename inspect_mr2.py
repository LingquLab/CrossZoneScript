#!/usr/bin/env python3
"""Generic silent-SSH inspector for language_only_adapter.py, from-mr CLI flags, and worker idle scan."""

from __future__ import annotations

import argparse
import concurrent.futures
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
        ips = args["ips"]
        wport = int(args.get("wport", 2222))
        code = (
            "import concurrent.futures, json, subprocess\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            f"ips = {ips!r}\n"
            f"wport = {wport}\n"
            "la = (psrc / 'PanGu/data_pipeline/omni/language_only_adapter.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "la_snip = '\\n'.join(f'{i+1}: {la[i]}' for i in range(max(0, 260), min(len(la), 380)))[:3500]\n"
            "la_head = '\\n'.join(f'{i+1}: {la[i]}' for i in range(0, min(len(la), 100)))[:2500]\n"
            "mr_flags = []\n"
            "for p in sorted((psrc / 'PanGu/utils/arguments').rglob('*.py')):\n"
            "    ls = p.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "    for i, l in enumerate(ls):\n"
            "        if any(k in l for k in ('from-mr', 'from_mr', 'training-modality', 'training_modality', 'simple-blend', 'offline-dataset')):\n"
            "            mr_flags.append(f'{p.relative_to(psrc)}:{i+1}: {l.strip()[:140]}')\n"
            "def chk(item):\n"
            "    wi, ip = item\n"
            "    py = 'import json,subprocess; s=subprocess.run([\"npu-smi\",\"info\"],capture_output=True,text=True,timeout=10).stdout; idle=sum(1 for l in s.splitlines() if \"No running processes found in NPU\" in l); busy=[l.strip()[:80] for l in s.splitlines() if l.startswith(\"|\") and \"NA\" in l and \"No running\" not in l][:2]; print(\"B\"); print(json.dumps({\"i\":idle,\"b\":busy})); print(\"E\")'\n"
            "    av = ['python3','-B','-'] if wi == 0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR',f'root@{ip}','python3 -B -']\n"
            "    try:\n"
            "        r = subprocess.run(av, input=py, capture_output=True, text=True, timeout=18)\n"
            "        so = (r.stdout or '').replace('\\r','')\n"
            "        if 'B\\n' in so and 'E' in so:\n"
            "            return str(wi), {'ip': ip, **json.loads(so.split('B\\n',1)[1].split('E',1)[0].strip())}\n"
            "        return str(wi), {'ip': ip, 'rc': r.returncode}\n"
            "    except Exception as ex:\n"
            "        return str(wi), {'ip': ip, 'err': str(ex)[:80]}\n"
            "scan = {}\n"
            "with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:\n"
            "    for k, v in ex.map(chk, ips):\n"
            "        scan[k] = v\n"
            "out = {'mr_flags': mr_flags[:25], 'la_head': la_head, 'la_snip': la_snip, 'la_len': len(la), 'scan': scan}\n"
            "print('BEGIN_M2')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_M2')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_M2" in so and "END_M2" in so:
            sys.stdout.write(so.split("BEGIN_M2", 1)[1].split("END_M2", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
