#!/usr/bin/env python3
"""Read-only fetch of Ascend plog aicore exception details on worker-0."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)

def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key("public_huabei3_fp8", [Path.home() / ".ssh", Path.home(), Path.cwd()])
    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p 30360 '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
    )
    ssh_base = [
        ssh_bin, "-i", str(key_file), "-p", "30000",
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", "-o", f"ProxyCommand={proxy_cmd}",
        "root@10.129.109.130",
    ]
    py = r"""
import glob, json, os, subprocess

# Find newest plog files mentioning ERROR / exception / timeout / aicore
cmd = "grep -rnE 'aicore|exception|timeout|DFX|AIC_ERROR|AIV_ERROR|PC|vec|mte|ERR_INFO|fault' /tmp/tilexr/admin/plog/ 2>/dev/null | tail -n 60"
p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=20)
# Also check rank_1..7 .out and .err in v0_base_f08ee25_all
r_err = {}
for r in range(8):
    ep = f"/tmp/tilexr/admin/logs/v0_base_f08ee25_all/rank_{r}.err"
    op = f"/tmp/tilexr/admin/logs/v0_base_f08ee25_all/rank_{r}.out"
    if os.path.exists(ep):
        e = open(ep, errors="replace").read().strip()
        o = open(op, errors="replace").read().strip() if os.path.exists(op) else ""
        if e:
            r_err[f"r{r}"] = {"err": e[-600:], "out_tail": o[-300:]}
print("__PLOG__" + json.dumps({"plog_hits": p.stdout.splitlines()[-40:], "v0_errs": r_err}, ensure_ascii=False))
"""
    b = base64.b64encode(py.encode("utf-8")).decode("ascii")
    p = subprocess.run(
        [*ssh_base, f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    idx = p.stdout.find("__PLOG__")
    if idx >= 0:
        print(clean_text(p.stdout[idx + 8:]))
    else:
        print(clean_text(json.dumps({"rc": p.returncode, "out": p.stdout[-400:], "err": p.stderr[-400:]})))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
