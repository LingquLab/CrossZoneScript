#!/usr/bin/env python3
"""Read-only check of ma-w0 npu-smi info raw format and running train.py processes."""

import json
import os
import subprocess
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"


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
    candidates.sort(key=lambda x: (not x.endswith(".pem"), len(x)))
    return candidates[0]


def main():
    key_path = find_ssh_key()
    script = r"""
echo "===NPU_SMI==="
npu-smi info | tail -n 35
echo "===PGREP==="
pgrep -af "train.py" | head -n 30
echo "===PGREP_CNT==="
pgrep -fc "train.py" || echo 0
echo "===END==="
"""
    cmd = [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", "bash --noprofile --norc -s",
    ]
    p = subprocess.run(cmd, input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    out = p.stdout.decode("utf-8", errors="replace")
    seg = out.split("===NPU_SMI===", 1)[1].split("===END===", 1)[0] if "===NPU_SMI===" in out else out[-2000:]
    print(json.dumps({"rc": p.returncode, "output": seg[:4000]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
