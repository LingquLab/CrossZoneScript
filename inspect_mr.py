#!/usr/bin/env python3
"""Generic silent-SSH script to clean own leftover smoke procs and inspect is_dataset_from_mr dataset path."""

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
        ips = args["ips"]
        wport = int(args.get("wport", 2222))
        tmp_root = args["tmp"]
        code = (
            "import json, os, signal, subprocess, time\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            f"ips = {ips!r}\n"
            f"wport = {wport}\n"
            f"tmp_root = {tmp_root!r}\n"
            "hits = []\n"
            "for p in sorted((psrc / 'PanGu').rglob('*.py')):\n"
            "    txt = p.read_text(encoding='utf-8', errors='replace')\n"
            "    if 'is_dataset_from_mr' in txt or 'Language-only Omni' in txt:\n"
            "        ls = txt.splitlines()\n"
            "        for i, l in enumerate(ls):\n"
            "            if 'is_dataset_from_mr' in l or 'Language-only Omni' in l or 'is-dataset-from-mr' in l:\n"
            "                hits.append(f'{p.relative_to(psrc)}:{i+1}: {l.strip()[:140]}')\n"
            "dp_rel = 'PanGu/data_pipeline/omni_dataset_provider.py'\n"
            "dp = (psrc / dp_rel).read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "mr_snip = ''\n"
            "for i, l in enumerate(dp):\n"
            "    if 'Language-only Omni' in l:\n"
            "        mr_snip = '\\n'.join(f'{j+1}: {dp[j]}' for j in range(max(0, i-20), min(len(dp), i+60)))[:3000]\n"
            "        break\n"
            "# Also inspect mr dataset class referenced there\n"
            "arg_hits = [h for h in hits if 'arguments' in h or 'add_argument' in h]\n"
            "# Clean only our own leftover torchrun/launch_omni procs\n"
            "clean_py = (\n"
            "  'import json, os, signal, subprocess, time\\n'\n"
            "  'me = os.getpid()\\n'\n"
            "  'killed = []\\n'\n"
            "  'for pid in os.listdir(\"/proc\"):\\n'\n"
            "  '  if not pid.isdigit() or int(pid) == me: continue\\n'\n"
            "  '  try: c = open(f\"/proc/{pid}/cmdline\",\"rb\").read().replace(bytes([0]),b\" \").decode(\"utf-8\",\"replace\")\\n'\n"
            "  '  except OSError: continue\\n'\n"
            "  f'  if \"PanGu.entrypoints.pretrain_omni\" in c or \"launch_omni_\" in c or (\"torchrun\" in c and {tmp_root!r} in c):\\n'\n"
            "  '    try: os.kill(int(pid), signal.SIGKILL); killed.append(int(pid))\\n'\n"
            "  '    except OSError: pass\\n'\n"
            "  'if killed: time.sleep(2.0)\\n'\n"
            "  'smi = subprocess.run([\"npu-smi\",\"info\"], capture_output=True, text=True, timeout=10).stdout\\n'\n"
            "  'idle = sum(1 for ln in smi.splitlines() if \"No running processes found in NPU\" in ln)\\n'\n"
            "  'print(\"BEGIN_C\"); print(json.dumps({\"killed\": killed, \"idle\": idle})); print(\"END_C\")\\n'\n"
            ")\n"
            "nodes = {}\n"
            "for idx, ip in enumerate(ips):\n"
            "    av = ['python3', '-B', '-'] if idx == 0 else ['ssh', '-F', 'none', '-T', '-i', '/root/.ssh/id_rsa', '-p', str(wport), '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'LogLevel=ERROR', f'root@{ip}', 'python3 -B -']\n"
            "    r = subprocess.run(av, input=clean_py, capture_output=True, text=True, timeout=25)\n"
            "    so = (r.stdout or '').replace('\\r', '')\n"
            "    nodes[str(idx)] = json.loads(so.split('BEGIN_C',1)[1].split('END_C',1)[0].strip()) if 'BEGIN_C' in so and 'END_C' in so else {'rc': r.returncode}\n"
            "out = {'arg_hits': arg_hits[:10], 'hits': hits[:30], 'mr_snip': mr_snip, 'nodes': nodes}\n"
            "print('BEGIN_MR')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_MR')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_MR" in so and "END_MR" in so:
            sys.stdout.write(so.split("BEGIN_MR", 1)[1].split("END_MR", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 500)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
