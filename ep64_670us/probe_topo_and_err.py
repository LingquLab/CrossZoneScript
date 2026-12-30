#!/usr/bin/env python3
"""Read-only probe: discover exact 8+8 SuperNode grouping on e2183165 + inspect C1_R3_Rot8_V3 failure."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(REPO_ROOT / "modelarts"))

import modelarts_workers as mw  # noqa: E402

JOB_TEXT = r"""
作业ID
e2183165-fefb-4cc7-b433-e8600ecf10c1
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:30096
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 12.16.6.6
worker-1: 12.16.62.120
worker-2: 12.16.19.143
worker-3: 12.16.42.19
worker-4: 12.16.36.174
worker-5: 12.16.19.162
worker-6: 12.16.16.58
worker-7: 12.16.59.207
worker-8: 12.16.60.222
worker-9: 12.16.40.155
worker-10: 12.16.39.86
worker-11: 12.16.4.52
worker-12: 12.16.19.178
worker-13: 12.16.52.127
worker-14: 12.16.46.137
worker-15: 12.16.45.162
"""

PY_BODY = r"""
import glob, json, os, re, subprocess

def run(cmd):
    try:
        return subprocess.check_output(cmd, shell=True, text=True, stderr=subprocess.STDOUT, timeout=8).strip()
    except Exception as e:
        return ""

res = {}
res["ip"] = run("hostname -I").split()[0] if run("hostname -I") else ""
# Check superpod/chassis/eid/hccn/hccl_json
for k, cmd in [
    ("sp_info", "npu-smi info -t sp-info -i 0"),
    ("board", "npu-smi info -t board -i 0 | grep -iE 'super|pod|chassis|frame|server|slot|node'"),
    ("urma", "urma_admin show 2>/dev/null | head -n 6"),
    ("eid", "head -n 2 /sys/class/ubcore/*/eid 2>/dev/null"),
    ("hccl_env", "env | grep -iE 'SUPER|POD|RACK|HCCL|RANK_TABLE|HOST_IP|NODE' | head -n 10"),
]:
    v = run(cmd)
    if v:
        res[k] = v[:220]

# Check hccl json on worker-0
h = os.uname().nodename
if h.endswith("-0"):
    for p in ["/user/config/jobstart_hccl.json", "/etc/rank_table.json", "/home/ma-user/modelarts/hccl.json"]:
        if os.path.exists(p):
            res["hccl_file"] = p + ":" + open(p).read()[:500]
            break
    # Also check what files exist in /user/config or /etc/hccn*
    res["cfg_files"] = run("ls /user/config /etc/hccn* 2>/dev/null")[:200]

# On worker-8, read why C1_R3_Rot8_V3 failed
if h.endswith("-8"):
    ldir = "/tmp/tilexr/hapi-dhp/ma-job-e2183165-fefb-4cc7-b433-e8600ecf10c1/ep64_670us/clean_C1_R3_Rot8_V3"
    err_lines = []
    for p in sorted(glob.glob(ldir + "/launcher_n*.log") + glob.glob(ldir + "/full5-node*/*.log")):
        txt = open(p, errors="replace").read()
        if any(w in txt for w in ("FAIL", "ERROR", "Error", "abort", "Abort", "timeout", "Timeout", "Traceback", "mismatch", "Exception", "rc=")):
            err_lines.append(os.path.basename(p) + ": " + txt[-350:])
    if not err_lines:
        for p in sorted(glob.glob(ldir + "/launcher_n*.log")):
            err_lines.append(os.path.basename(p) + ": " + open(p, errors="replace").read()[-250:])
    res["v3_err"] = err_lines[:4]

print(json.dumps(res, ensure_ascii=False))
""".strip()

B64 = base64.b64encode(PY_BODY.encode("utf-8")).decode("ascii")
CMD = f"python3 -c \"import base64; exec(base64.b64decode('{B64}').decode())\""


def main() -> int:
    parsed = mw.parse_job_text(JOB_TEXT)
    home = Path.home()
    key = mw.find_private_key(
        parsed["key_pair"],
        [d for d in (home / ".ssh", home / "Downloads", home / "Desktop", home / "Documents") if d.is_dir()],
    )
    if key is None:
        sys.stderr.write("KEY_NOT_FOUND\n")
        return 2
    res = mw.run_remote(parsed, key, (30000, 30200), 31000, CMD, None, 60)
    out = {}
    for w in res.get("workers", []):
        raw = (w.get("stdout") or "").strip().splitlines()
        line = raw[-1] if raw else ""
        try:
            out[w["name"]] = json.loads(line)
        except Exception:
            out[w["name"]] = {"raw": line[-200:], "ok": w.get("ok")}
    print(json.dumps(out, ensure_ascii=False)[:14000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
