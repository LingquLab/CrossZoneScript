"""Inspect remote build.log, CANN hcomm headers, and python/torch_npu paths."""

from __future__ import annotations

import argparse
from ipaddress import IPv4Address
import json
from pathlib import Path

import paramiko

from common import JOB_DIR, connect, password, remote_run, silence_paramiko


INSPECT_SH = r'''
set -e
echo "===BUILD_LOG==="
cat /var/tmp/exp-urma-bench-connect-eb3252e/build.log 2>&1 | head -n 120
echo "===HCOMM_HEADERS==="
source "$(cat /var/tmp/exp-urma-bench-connect-eb3252e/cann-path.txt)" >/dev/null 2>&1
HCOMM_H=$(find -L "$ASCEND_HOME_PATH" -maxdepth 6 -path '*/hcomm/hcomm_res.h' -print -quit)
echo "HCOMM_H=$HCOMM_H"
if [ -n "$HCOMM_H" ]; then
    grep -nE 'typedef|struct |EndpointDesc|HcommEndpoint|HcommChannel|HcommMem|COMM_PROTOCOL|COMM_ENGINE|HcommStatus' "$HCOMM_H" | head -n 100
fi
echo "===PY_CHECK==="
for p in /home/anaconda3/bin/python3 /home/anaconda3/envs/*/bin/python3 /usr/local/python*/bin/python3 /opt/*/bin/python3; do
    if [ -x "$p" ]; then
        ok=0
        timeout 10 "$p" -c "import torch, torch_npu" >/dev/null 2>&1 && ok=1
        echo "$p torch_npu=$ok"
    fi
done
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    host = str(IPv4Address(args["host"]))
    silence_paramiko()
    secret = password()
    with paramiko.SSHClient() as client:
        connect(client, host, secret)
        rc, out, err = remote_run(client, ["bash", "-c", INSPECT_SH], 45, max_bytes=60000)
    text = out.decode(errors="replace")
    if rc != 0:
        raise SystemExit(f"rc={rc} err={err.decode(errors='replace')[:1000]}")
    print(text[:50000], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
