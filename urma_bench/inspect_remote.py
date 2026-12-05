"""Inspect torch_npu availability on host and inside containers."""

from __future__ import annotations

import argparse
from ipaddress import IPv4Address
import json
from pathlib import Path

import paramiko

from common import connect, password, remote_run, silence_paramiko


INSPECT_SH = r'''
set -e
source "$(cat /var/tmp/exp-urma-bench-connect-eb3252e/cann-path.txt)" >/dev/null 2>&1
echo "===SITE_PACKAGES==="
ls -d /home/anaconda3/lib/python*/site-packages/torch_npu /home/anaconda3/envs/*/lib/python*/site-packages/torch_npu 2>/dev/null || true
echo "===TRY_IMPORT==="
for sp in /home/anaconda3/lib/python*/site-packages/torch_npu /home/anaconda3/envs/*/lib/python*/site-packages/torch_npu; do
    if [ -d "$sp" ]; then
        py="$(dirname "$(dirname "$(dirname "$sp")")")/bin/python3"
        echo "--- $py ---"
        timeout 15 "$py" -c "import torch, torch_npu; print('OK', torch.__version__, torch_npu.__version__)" 2>&1 || true
        break
    fi
done
echo "===CONTAINER_CHECK==="
for c in m00663269_lueelu_megamoe d00997278-20261203-DeepEP-Ascend deepep_test; do
    if docker ps --format '{{.Names}}' | grep -qx "$c"; then
        echo "--- container $c ---"
        timeout 15 docker exec "$c" bash -c 'which python3; python3 -c "import torch, torch_npu; print(\"OK\", torch.__version__, torch_npu.__version__)" 2>&1 | tail -n 3; ls -d /etc/hccl_rootinfo.json /var/tmp 2>&1' || true
        break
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
        rc, out, err = remote_run(client, ["bash", "-c", INSPECT_SH], 45, max_bytes=32768)
    text = out.decode(errors="replace")
    if rc != 0:
        raise SystemExit(f"rc={rc} err={err.decode(errors='replace')[:1000]}")
    print(text[:30000], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
