#!/usr/bin/env python3
"""Phase 2 driver on green Windows: streams remote_run_dc32_64p.py to worker-0 python3 -."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def find_ssh_key() -> str:
    home = Path.home()
    candidates = []
    for base in [home / ".ssh", Path("C:/Users") / os.environ.get("USERNAME", "") / ".ssh"]:
        if not base.exists():
            continue
        for pat in [f"{KEY_NAME}", f"{KEY_NAME}.pem", f"{KEY_NAME}*.pem", f"*{KEY_NAME}*"]:
            for p in base.glob(pat):
                if p.is_file() and p.suffix != ".pub":
                    candidates.append(str(p))
    if not candidates:
        raise RuntimeError(f"SSH private key matching {KEY_NAME} not found")
    candidates.sort(key=lambda x: (not x.endswith(".pem"), len(x)))
    return candidates[0]


def extract_marker(text: str, begin: str, end: str) -> str:
    i = text.find(begin)
    j = text.find(end, i + len(begin)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"markers not found: out={text[-1500:]}")
    return text[i + len(begin):j].strip()


def main():
    t0 = time.time()
    key_path = find_ssh_key()
    remote_py = Path(__file__).with_name("remote_run_dc32_64p.py").read_bytes()
    cmd = [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=12",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", "python3 -",
    ]
    proc = subprocess.run(cmd, input=remote_py, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2400)
    out = clean_text(proc.stdout.decode("utf-8", errors="replace"))
    err = clean_text(proc.stderr.decode("utf-8", errors="replace"))
    if proc.returncode != 0:
        raise RuntimeError(f"rc={proc.returncode} out={out[-1500:]} err={err[-1500:]}")
    data = json.loads(extract_marker(out, "===BEGIN_RUN_RES===", "===END_RUN_RES==="))
    data["driver_elapsed_s"] = round(time.time() - t0, 1)
    txt = clean_text(json.dumps(data, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        # Trim profile_summary_text first if needed
        if "profile_summary_text" in data:
            data["profile_summary_text"] = data["profile_summary_text"][:4000]
        txt = clean_text(json.dumps(data, ensure_ascii=False))[:60000]
    print(txt)
    if data.get("status") not in ("PASS", "POLL_TIMEOUT"):
        sys.stderr.write(txt[:2800] + "\n")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
