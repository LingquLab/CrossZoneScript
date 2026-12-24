#!/usr/bin/env python3
"""Safely launch 1 clean 8-rank synthetic train.py keepalive on ma-w0 (no self-pkill)."""

import json
import os
import subprocess
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"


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
    script = f"""set -euo pipefail
TRAIN_DIR="{TRAIN_DIR}"
PYBIN=""
for cand in /home/ma-user/anaconda3/envs/*/bin/python3 /home/ma-user/anaconda3/bin/python3 /usr/local/python*/bin/python3; do
    if [ -x "$cand" ] && "$cand" -c "import torch, torch_npu" >/dev/null 2>&1; then
        PYBIN="$cand"
        break
    fi
done
if [ -z "$PYBIN" ]; then
    echo "===KA===NO_TORCH_NPU_PYTHON===END==="
    exit 1
fi
source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
cd "$TRAIN_DIR"
EXISTING=$(pgrep -fc "synthetic-training-20261221T022447Z/[t]rain.py" 2>/dev/null || true)
EXISTING="${{EXISTING:-0}}"
if [ "$EXISTING" -eq 0 ]; then
    PIDS=""
    for r in 0 1 2 3 4 5 6 7; do
        nohup "$PYBIN" "$TRAIN_DIR/train.py" "$r" 3600 </dev/null >"$TRAIN_DIR/rank${{r}}.log" 2>&1 &
        PIDS="$PIDS $!"
    done
    sleep 4
    ALIVE=$(pgrep -fc "synthetic-training-20261221T022447Z/[t]rain.py" 2>/dev/null || true)
    echo "===KA===LAUNCHED py=$PYBIN alive=${{ALIVE:-0}} pids=$PIDS===END==="
else
    echo "===KA===ALREADY_RUNNING alive=$EXISTING===END==="
fi
"""
    cmd = [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", "bash --noprofile --norc -s",
    ]
    p = subprocess.run(cmd, input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    out = p.stdout.decode("utf-8", errors="replace")
    seg = out.split("===KA===", 1)[1].split("===END===", 1)[0].strip() if "===KA===" in out else out[-400:]
    print(json.dumps({"rc": p.returncode, "keepalive": seg}, ensure_ascii=False))


if __name__ == "__main__":
    main()
