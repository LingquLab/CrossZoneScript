#!/usr/bin/env python3
"""Inspect jobstart_hccl.json physical topology for all 16 workers + check why node1..7 failed in C1_R3_Rot8_V3."""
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

PY_W0 = r"""
import json
d = json.load(open('/user/config/jobstart_hccl.json'))
rl = d.get('rank_list', [])
for w in range(16):
    r = rl[w * 8]
    lv0 = r['level_list'][0]
    a0 = lv0['rank_addr_list'][0]['addr']
    lv1 = r['level_list'][1]['net_instance_id'] if len(r['level_list']) > 1 else ''
    print(f"w{w:02d} local_id={r.get('local_id')} net0={lv0['net_instance_id'][:12]} net1={lv1[:12]} eid0={a0}")
""".strip()

PY_W_ERR = r"""
import glob, os
h = os.uname().nodename
ldir = '/tmp/tilexr/hapi-dhp/ma-job-e2183165-fefb-4cc7-b433-e8600ecf10c1/ep64_670us/clean_C1_R3_Rot8_V3'
files = sorted(glob.glob(ldir + '/launcher_n*.log'))
if not files:
    print(h + ': no log')
else:
    txt = open(files[0], errors='replace').read()
    ok = 'FULL5_BENCH_SUMMARY' in txt or '"status": "PASS"' in txt or '"ok": true' in txt
    tail = txt[-260:].replace('\n', ' | ')
    print(f"{h}: ok={ok} tail={tail}")
""".strip()


def main() -> int:
    parsed = mw.parse_job_text(JOB_TEXT)
    home = Path.home()
    key = mw.find_private_key(
        parsed["key_pair"],
        [d for d in (home / ".ssh", home / "Downloads", home / "Desktop", home / "Documents") if d.is_dir()],
    )
    b0 = base64.b64encode(PY_W0.encode()).decode()
    r0 = mw.run_remote(parsed, key, (30000, 30200), 31000, f"python3 -c \"import base64; exec(base64.b64decode('{b0}').decode())\"", ["worker-0"], 30)
    print("=== HCCL TOPOLOGY ===")
    for w in r0.get("workers", []):
        print((w.get("stdout") or "").strip())

    be = base64.b64encode(PY_W_ERR.encode()).decode()
    re_ = mw.run_remote(parsed, key, (30000, 30200), 31000, f"python3 -c \"import base64; exec(base64.b64decode('{be}').decode())\"", [f"worker-{i}" for i in range(8, 16)], 30)
    print("=== C1_R3_Rot8_V3 LOGS (w8..w15) ===")
    for w in re_.get("workers", []):
        print((w.get("stdout") or "").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
