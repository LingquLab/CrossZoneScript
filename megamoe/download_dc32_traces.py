#!/usr/bin/env python3
"""Download the 64P fused dc32 Perfetto trace & summary files from ModelArts worker-0
to the green Windows machine's Downloads folder, using banner-safe base64 + SHA-256 verification.
"""

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"

REMOTE_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261224_135908_dc32_fused_64p/profile"
FILES = [
    "chrome_trace_rank0_rank0.json",
    "chrome_trace_slowest_rank62.json",
    "profile_cluster_summary.json",
]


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


def download_one(key_path: str, remote_path: str, local_path: Path) -> dict:
    script = (
        f"set -euo pipefail\n"
        f"sha=$(sha256sum '{remote_path}' | awk '{{print $1}}')\n"
        f"echo \"===SHA===$sha===END_SHA===\"\n"
        f"echo \"===B64===\"\n"
        f"base64 -w0 '{remote_path}'\n"
        f"echo\n"
        f"echo \"===END_B64===\"\n"
    )
    cmd = [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", "bash --noprofile --norc -s",
    ]
    proc = subprocess.run(cmd, input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"ssh failed rc={proc.returncode} err={proc.stderr.decode('utf-8','replace')[-400:]}")
    out = proc.stdout.decode("utf-8", errors="replace")
    if "===SHA===" not in out or "===B64===" not in out or "===END_B64===" not in out:
        raise RuntimeError(f"missing markers for {remote_path}: tail={out[-300:]}")
    remote_sha = out.split("===SHA===", 1)[1].split("===END_SHA===", 1)[0].strip()
    b64_str = out.split("===B64===", 1)[1].split("===END_B64===", 1)[0].strip()
    raw = base64.b64decode(b64_str)
    local_sha = hashlib.sha256(raw).hexdigest()
    if remote_sha and local_sha != remote_sha:
        raise RuntimeError(f"sha256 mismatch for {remote_path}: remote={remote_sha} local={local_sha}")
    # Validate JSON integrity
    json.loads(raw.decode("utf-8"))
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_bytes(raw)
    return {
        "file": local_path.name,
        "local_path": str(local_path),
        "bytes": len(raw),
        "sha256": local_sha[:16],
        "json_valid": True,
    }


def main():
    key_path = find_ssh_key()
    dest_dir = Path.home() / "Downloads" / "20261224_135908_dc32_fused_64p"
    dest_dir.mkdir(parents=True, exist_ok=True)
    downloaded = []
    for fn in FILES:
        downloaded.append(download_one(key_path, f"{REMOTE_DIR}/{fn}", dest_dir / fn))
    print(json.dumps({
        "status": "OK",
        "dest_dir": str(dest_dir),
        "files": downloaded,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
