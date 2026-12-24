#!/usr/bin/env python3
"""Read-only check of rank_0..63 logs from 20261224_133049_dc32_fused_64p to see which ranks failed on epoch 25."""
import json, os, re, subprocess
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"

def clean(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))

def find_key():
    for base in [Path.home() / ".ssh", Path("C:/Users") / os.environ.get("USERNAME", "") / ".ssh"]:
        if not base.exists(): continue
        for p in base.glob(f"*{KEY_NAME}*"):
            if p.is_file() and p.suffix != ".pub":
                return str(p)
    raise RuntimeError("key not found")

REMOTE_PY = r'''
import glob, json, os
base = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261224_133049_dc32_fused_64p/run1_bench_w10_i20"
fails = {}
for lp in sorted(glob.glob(f"{base}/**/rank_*.log", recursive=True)):
    txt = open(lp, errors="replace").read()
    lines = [ln for ln in txt.splitlines() if any(k in ln for k in ("FAIL", "abort", "error", "ERROR", "incomplete", "missed", "terminate"))]
    if lines:
        key = lines[-1]
        fails.setdefault(key, []).append(os.path.basename(lp))
print("===RES===")
print(json.dumps({"distinct_errors": {k: {"count": len(v), "sample": v[:6]} for k, v in fails.items()}}, ensure_ascii=False))
print("===END===")
'''

def main():
    key = find_key()
    p = subprocess.run(
        ["ssh", "-i", key, "-p", GATEWAY_PORT, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
         "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=15",
         f"{GATEWAY_USER}@{GATEWAY_HOST}", "python3 -"],
        input=REMOTE_PY.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45,
    )
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    i = out.find("===RES==="); j = out.find("===END===", i + 9) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"rc={p.returncode} out={out[-800:]}")
    print(out[i+9:j].strip())

if __name__ == "__main__":
    main()
