#!/usr/bin/env python3
"""Generic silent-SSH worker-0..15 idle scanner and 32P ranktable builder."""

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
        ips = args["ips"]
        wport = int(args.get("wport", 2222))
        code = (
            "import concurrent.futures, json, subprocess\n"
            f"ips = {ips!r}\n"
            "def chk(item):\n"
            "    idx, ip = item\n"
            "    cmd = 'npu-smi info 2>&1 | tail -n 18'\n"
            "    av = ['bash','-c',cmd] if idx==0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','" + str(wport) + "','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR',f'root@{ip}',cmd]\n"
            "    p = subprocess.run(av, capture_output=True, text=True, timeout=15)\n"
            "    out = (p.stdout or '')\n"
            "    idle = out.count('No running processes found in NPU')\n"
            "    return str(idx), {'ip': ip, 'rc': p.returncode, 'idle': idle, 'sample': out.splitlines()[-4:] if idle != 8 else []}\n"
            "res = {}\n"
            "with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:\n"
            "    for k, v in ex.map(chk, list(enumerate(ips))):\n"
            "        res[k] = v\n"
            "print('BEGIN_SC')\n"
            "print(json.dumps(res, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_SC')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_SC" in so and "END_SC" in so:
            sys.stdout.write(so.split("BEGIN_SC", 1)[1].split("END_SC", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
