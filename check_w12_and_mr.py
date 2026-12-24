#!/usr/bin/env python3
"""Generic silent-SSH probe for worker-0 status, idle high-worker SSH mesh, and GPTFromMRDataset schema."""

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
        cand_ips = args["cand_ips"]
        wport = int(args.get("wport", 2222))
        code = (
            "import json, subprocess\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            f"cand = {cand_ips!r}\n"
            f"wport = {wport}\n"
            "s0 = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
            "w0_busy = [l.strip()[:100] for l in s0.splitlines() if 'full' in l.lower() or 'python' in l.lower()][:4]\n"
            "w0_idle = sum(1 for l in s0.splitlines() if 'No running processes found in NPU' in l)\n"
            "w0_head = s0.splitlines()[:10]\n"
            "mr = (psrc / 'PanGu/data_pipeline/gpt_from_mr_dataset.py').read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "mr_snip = '\\n'.join(f'{i+1}: {mr[i]}' for i in range(0, min(len(mr), 110)))[:3500]\n"
            "# Check if first candidate has /root/.ssh/id_rsa and can reach others\n"
            "c0 = cand[0]\n"
            "chk_mesh = (\n"
            "  'import json, os, subprocess\\n'\n"
            "  'has_k = os.path.isfile(\"/root/.ssh/id_rsa\")\\n'\n"
            "  'smi = subprocess.run([\"npu-smi\",\"info\"],capture_output=True,text=True,timeout=10).stdout\\n'\n"
            "  'idle = sum(1 for l in smi.splitlines() if \"No running processes found in NPU\" in l)\\n'\n"
            "  f'peers = {cand[1:]!r}\\n'\n"
            "  'reach = {}\\n'\n"
            "  'for ip in peers:\\n'\n"
            f"  '    r = subprocess.run([\"ssh\",\"-F\",\"none\",\"-T\",\"-i\",\"/root/.ssh/id_rsa\",\"-p\",{str(wport)!r},\"-o\",\"StrictHostKeyChecking=no\",\"-o\",\"UserKnownHostsFile=/dev/null\",\"-o\",\"BatchMode=yes\",\"-o\",\"ConnectTimeout=8\",\"-o\",\"LogLevel=ERROR\",f\"root@{{ip}}\",\"echo OK\"],capture_output=True,text=True,timeout=15)\\n'\n"
            "  '    reach[ip] = (r.returncode == 0 and \"OK\" in (r.stdout or \"\"))\\n'\n"
            "  'print(\"BM\"); print(json.dumps({\"has_k\": has_k, \"idle\": idle, \"reach\": reach})); print(\"EM\")\\n'\n"
            ")\n"
            "av = ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','LogLevel=ERROR',f'root@{c0}','python3 -B -']\n"
            "rm = subprocess.run(av, input=chk_mesh, capture_output=True, text=True, timeout=40)\n"
            "so = (rm.stdout or '').replace('\\r','')\n"
            "mesh = json.loads(so.split('BM\\n',1)[1].split('EM',1)[0].strip()) if 'BM\\n' in so and 'EM' in so else {'rc': rm.returncode, 'err': (rm.stderr or '')[-200:]}\n"
            "out = {'w0_idle': w0_idle, 'w0_busy': w0_busy, 'w0_head': w0_head[:6], 'c0_mesh': mesh, 'mr_snip': mr_snip, 'mr_len': len(mr)}\n"
            "print('BEGIN_CW')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_CW')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=70, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_CW" in so and "END_CW" in so:
            sys.stdout.write(so.split("BEGIN_CW", 1)[1].split("END_CW", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
