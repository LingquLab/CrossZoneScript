#!/usr/bin/env python3
"""Read-only status check of ma-ablation-5acee progress on worker-0 + fetch Iter 25 trace (gz_b64)."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

ENTRY_PORT = 30360
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
W0_IP = "10.129.109.130"
W0_PORT = 30000
KEY_PAIR = "public_huabei3_fp8"
PRIOR_TRACE = (
    "/mnt/sfsturbo/tilexr/workspaces/admin/runs/split32_64p_0c6e6b5/"
    "out_fm_first_rcq0_static_compact/T1024_rank0000_trace.json"
)


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if not key_file:
        print(json.dumps({"ok": False, "error": "key_not_found"}))
        return 1

    proxy_cmd = (
        f'"{ssh_bin}" -i "{key_file}" -p {ENTRY_PORT} '
        f'-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-o ConnectTimeout=12 -W %h:%p root@{ENTRY_HOST}'
    )
    ssh_base = [
        ssh_bin, "-i", str(key_file), "-p", str(W0_PORT),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=12",
        "-o", "LogLevel=ERROR", "-o", f"ProxyCommand={proxy_cmd}",
        f"root@{W0_IP}",
    ]

    check_py = r"""
import glob, json, os, subprocess

done = sorted(glob.glob("/mnt/sfsturbo/tilexr/workspaces/admin/runs/ablation_5acee/*/T1024_rank0000_trace.json"))
logs = sorted(glob.glob("/tmp/tilexr/admin/logs/*/rank_0.out"))
bench_hits = {}
for lp in logs:
    try:
        txt = open(lp, "r", errors="replace").read()
    except Exception:
        continue
    tag = os.path.basename(os.path.dirname(lp))
    lines = [ln.strip() for ln in txt.splitlines() if any(k in ln for k in ("[MULTIRANK-BENCH]", "[MULTIRANK-VERIFY]", "TTFB(us):", "[DISPATCH-TRACE]", "FAIL", "ERROR"))]
    bench_hits[tag] = lines[:6]

ps = subprocess.run("ps -eo pid,etime,cmd | grep -E 'bisheng|g\\+\\+|dispatch_multirank_host' | grep -v grep || true",
                    shell=True, capture_output=True, text=True, timeout=10).stdout.strip().splitlines()[:8]
print("__CHK__" + json.dumps({"done_traces": [os.path.basename(os.path.dirname(x)) for x in done], "logs": bench_hits, "active_ps": ps}))
"""
    b = base64.b64encode(check_py.encode("utf-8")).decode("ascii")
    p1 = subprocess.run(
        [*ssh_base, f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    status = {}
    idx = p1.stdout.find("__CHK__")
    if p1.returncode == 0 and idx >= 0:
        status = json.loads(p1.stdout[idx + 7:].splitlines()[0])
    else:
        status = {"rc": p1.returncode, "err": (p1.stdout + p1.stderr)[-200:]}

    # Also fetch Iter 25 trace (gz_b64)
    p2 = subprocess.run([*ssh_base, f"cat {PRIOR_TRACE}"], capture_output=True, timeout=30)
    trace_obj = {"ok": False, "rc": p2.returncode}
    if p2.returncode == 0 and p2.stdout:
        raw = p2.stdout
        out_dir = Path.home() / "Desktop" if (Path.home() / "Desktop").exists() else Path.home()
        dst = out_dir / "T1024_rank0000_trace_e3b3d85.json"
        dst.write_bytes(raw)
        gz = gzip.compress(raw, compresslevel=9)
        b64 = base64.b64encode(gz).decode("ascii")
        trace_obj = {
            "ok": True,
            "green_path": str(dst),
            "raw_bytes": len(raw),
            "gz_b64_bytes": len(b64),
            "gz_b64": b64,
        }

    print(clean_text(json.dumps({"ok": True, "ablation_progress": status, "prior_trace": trace_obj}, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
