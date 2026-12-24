#!/usr/bin/env python3
"""Read-only status probe for active dc32-64p-bench run on worker-0."""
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
import glob, json, os, subprocess
def sh(c, t=12):
    try:
        p = subprocess.run(["bash","--noprofile","--norc","-c",c], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=t)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "TIMEOUT"

res = {}
_, res["w0_ps"], _ = sh("ps -eo pid,etime,cmd | grep -E 'python3|full5|ssh|train\\.py' | grep -v grep | head -n 30")
runs = sorted(glob.glob("/mnt/sfsturbo/tilexr/workspaces/admin/runs/*dc32_fused_64p*"))
res["runs"] = runs[-3:]
if runs:
    rd = runs[-1]
    _, res["tree"], _ = sh(f"find '{rd}' -maxdepth 4 -printf '%TY-%Tm-%Td %TH:%TM:%TS %s %p\\n' 2>/dev/null | sort | tail -n 40")
    logs = sorted(glob.glob(f"{rd}/**/rank_0.log", recursive=True) + glob.glob(f"{rd}/**/rank_32.log", recursive=True) + glob.glob(f"{rd}/**/rank_*.log", recursive=True))
    res["sample_logs"] = {}
    for lp in logs[:4]:
        res["sample_logs"][lp] = open(lp, errors="replace").read()[-1200:]
_, res["w0_npu"], _ = sh("npu-smi info 2>/dev/null | awk '/Process id/{p=1;next} p&&/^\\|/{print}' | head -n 20")
_, res["w8_npu"], _ = sh("ssh -n -o BatchMode=yes -o ConnectTimeout=5 ma-w8 \"bash --noprofile --norc -c 'npu-smi info 2>/dev/null | awk \\\"/Process id/{p=1;next} p&&/^\\\\|/{print}\\\" | head -n 20'\"")
print("===ST===")
print(json.dumps(res, ensure_ascii=False))
print("===END===")
'''

def main():
    key = find_key()
    p = subprocess.run(
        ["ssh", "-i", key, "-p", GATEWAY_PORT, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
         "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=15",
         f"{GATEWAY_USER}@{GATEWAY_HOST}", "python3 -"],
        input=REMOTE_PY.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    )
    out = clean(p.stdout.decode("utf-8", errors="replace"))
    i = out.find("===ST==="); j = out.find("===END===", i + 8) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"rc={p.returncode} out={out[-800:]} err={clean(p.stderr.decode('utf-8','replace'))[-600:]}")
    print(out[i+8:j].strip()[:55000])

if __name__ == "__main__":
    main()
