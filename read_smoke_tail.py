#!/usr/bin/env python3
"""Generic silent-SSH inspector for multi-node training run tails, capture dir, and process check."""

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
            "-o", "LogLevel=ERROR",
            f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            "python3 -B -",
        ]
        run_root = args["run_root"]
        ips = args.get("ips", [])
        wport = int(args.get("wport", 2222))
        code = (
            "import concurrent.futures, json, os, signal, subprocess\n"
            "from pathlib import Path\n"
            f"rr = Path({run_root!r})\n"
            f"ips = {ips!r}\n"
            f"wport = {wport!r}\n"
            "out = {'logs': {}, 'capture': {}, 'procs': {}}\n"
            "for i in range(4):\n"
            "    lp = rr / 'smoke_C/logs' / f'node{i}.log'\n"
            "    if lp.is_file():\n"
            "        lines = lp.read_text(encoding='utf-8', errors='replace').splitlines()\n"
            "        iters = [ln[:160] for ln in lines if 'iteration' in ln or 'training_session' in ln or 'TileXR' in ln or 'RDMA' in ln or 'clock' in ln.lower() or 'timeout' in ln.lower() or 'hang' in ln.lower() or 'error' in ln.lower()][-20:]\n"
            "        out['logs'][str(i)] = {'lines': len(lines), 'tail': '\\n'.join(lines[-25:])[:1800], 'interesting': iters[:15]}\n"
            "cap = rr / 'smoke_C/capture'\n"
            "if cap.is_dir():\n"
            "    out['capture']['exists'] = True\n"
            "    out['capture']['entries'] = sorted(p.name for p in cap.iterdir())[:40]\n"
            "    r0 = cap / 'rank0'\n"
            "    if r0.is_dir():\n"
            "        out['capture']['rank0_files'] = sorted((p.name, p.stat().st_size) for p in r0.iterdir())\n"
            "        cj = r0 / 'clock.json'\n"
            "        if cj.is_file():\n"
            "            d = json.loads(cj.read_text(encoding='utf-8'))\n"
            "            out['capture']['rank0_clock'] = {k: d.get(k) for k in ('error_ns','frequency','offset_cycles','timings_ns','domains')}\n"
            "else:\n"
            "    out['capture']['exists'] = False\n"
            # Check leftover procs from smoke32p-r3 (read-only first!)
            "pcode = (\n"
            "    'import json, os\\n'\n"
            "    'rows=[]\\n'\n"
            "    'for pid in os.listdir(\"/proc\"):\\n'\n"
            "    '  if not pid.isdigit(): continue\\n'\n"
            "    '  try: c=open(f\"/proc/{pid}/cmdline\",\"rb\").read().replace(b\"\\x00\",b\" \").decode(\"utf-8\",\"replace\").strip()\\n'\n"
            "    '  except OSError: continue\\n'\n"
            "    '  if \"pretrain_omni\" in c or \"torchrun\" in c: rows.append({\"pid\":int(pid),\"cmd\":c[:120]})\\n'\n"
            "    'print(\"BEGIN_P\"); print(json.dumps(rows)); print(\"END_P\")\\n'\n"
            ")\n"
            "def chk(item):\n"
            "    idx, ip = item\n"
            "    av = ['python3','-B','-'] if idx==0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR',f'root@{ip}','python3 -B -']\n"
            "    p = subprocess.run(av, input=pcode, capture_output=True, text=True, timeout=20)\n"
            "    so = (p.stdout or '').replace('\\r','')\n"
            "    if 'BEGIN_P' in so and 'END_P' in so:\n"
            "        return str(idx), json.loads(so.split('BEGIN_P',1)[1].split('END_P',1)[0].strip())\n"
            "    return str(idx), {'err': (p.stderr or '')[-150:]}\n"
            "if ips:\n"
            "    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:\n"
            "        for k, v in ex.map(chk, list(enumerate(ips))):\n"
            "            out['procs'][k] = v\n"
            "print('BEGIN_TAIL_JSON')\n"
            "print(json.dumps(out, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_TAIL_JSON')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_TAIL_JSON" in so and "END_TAIL_JSON" in so:
            sys.stdout.write(so.split("BEGIN_TAIL_JSON", 1)[1].split("END_TAIL_JSON", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-400:], 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
