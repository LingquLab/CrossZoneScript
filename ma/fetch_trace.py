#!/usr/bin/env python3
"""Read-only fetch of T1024_rank0000_trace.json from worker-0 to green local disk + gzip/base64."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402
import run_bench_64p as rb  # noqa: E402

TRACE_PATH = (
    "/mnt/sfsturbo/tilexr/workspaces/admin/runs/split32_64p_0c6e6b5/"
    "out_fm_first_rcq0_static_compact/T1024_rank0000_trace.json"
)


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(rb.KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if not key_file:
        print(json.dumps({"ok": False, "error": "key_not_found"}))
        return 1
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {rb.ENTRY["port"]} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p {rb.ENTRY["user"]}@{rb.ENTRY["host"]}'
    )
    node0 = rb.NODES[0]
    cmd = [
        ssh_bin, "-i", str(key_file), "-p", str(node0["port"]),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15",
        "-o", f"ProxyCommand={proxy_cmd}",
        f'root@{node0["ip"]}',
        f"cat {TRACE_PATH}",
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=30)
    if res.returncode != 0 or not res.stdout:
        print(json.dumps({"ok": False, "rc": res.returncode}))
        return 1
    raw = res.stdout
    out_dir = Path.home() / "Desktop" if (Path.home() / "Desktop").exists() else Path.home()
    dst = out_dir / "T1024_rank0000_trace_caaed66.json"
    dst.write_bytes(raw)
    gz = gzip.compress(raw, compresslevel=9)
    b64 = base64.b64encode(gz).decode("ascii")
    print(json.dumps({
        "ok": True,
        "remote_path": TRACE_PATH,
        "green_path": str(dst),
        "raw_bytes": len(raw),
        "gz_b64_bytes": len(b64),
        "gz_b64": b64,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
