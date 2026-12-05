"""Inspect CommAddr definition in CANN headers and device-0 EID entries in /etc/hccl_rootinfo.json."""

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
echo "===COMM_ADDR_STRUCT==="
grep -rn -A 25 'struct CommAddr' "$ASCEND_HOME_PATH/aarch64-linux/include/" 2>/dev/null | head -n 60 || true
echo "===ROOTINFO_DEV0==="
python3 - <<'PY'
import json
d = json.loads(open("/etc/hccl_rootinfo.json").read())
def find_devs(obj):
    if isinstance(obj, dict):
        if "eids" in obj and ("device_id" in obj or "local_id" in obj):
            yield obj
        for v in obj.values():
            yield from find_devs(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from find_devs(v)
devs = list(find_devs(d))
print(f"num_devs={len(devs)}")
if devs:
    dev0 = devs[0]
    print("dev0_keys=", list(dev0.keys()), "device_id=", dev0.get("device_id"), "local_id=", dev0.get("local_id"))
    for i, e in enumerate(dev0.get("eids", [])):
        print(f"  eid[{i}]: addr={e.get('addr')} nports={len(e.get('ports', []))} ports={e.get('ports', [])[:2]}")
PY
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
        rc, out, err = remote_run(client, ["bash", "-c", INSPECT_SH], 30, max_bytes=32768)
    text = out.decode(errors="replace")
    if rc != 0:
        raise SystemExit(f"rc={rc} err={err.decode(errors='replace')[:1000]}")
    print(text[:30000], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
