#!/usr/bin/env python3
"""Read-only peek at ep64_670us_r3 progress across workers."""
from __future__ import annotations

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

CMD = (
    "bash -c 'echo BIN:$(ls -l /mnt/sfsturbo/tilexr/workspaces/hapi-dhp/repos/deepgemm-full5-670us-r3/bin_full5_ep64_670us_r3/full5_distributed_host 2>/dev/null | wc -l); "
    "D=/tmp/tilexr/hapi-dhp/ma-job-e2183165-fefb-4cc7-b433-e8600ecf10c1/ep64_670us_r3; "
    "if [ -d \"$D\" ]; then "
    "  for c in \"$D\"/clean_*; do [ -d \"$c\" ] || continue; echo \"=== $(basename $c) ===\"; grep -E \"FULL5_VERIFY|FULL5_BENCH_SUMMARY\" \"$c\"/launcher_n0.log 2>/dev/null || tail -n 3 \"$c\"/launcher_n0.log 2>/dev/null || true; done; "
    "fi; "
    "ps -eo pid,cmd | grep -E \"full5_distributed|bisheng|a5_zerocopy\" | grep -v grep | head -n 5 || true'"
)


def main() -> int:
    parsed = mw.parse_job_text(JOB_TEXT)
    home = Path.home()
    key = mw.find_private_key(
        parsed["key_pair"],
        [d for d in (home / ".ssh", home / "Downloads", home / "Desktop", home / "Documents") if d.is_dir()],
    )
    res = mw.run_remote(parsed, key, (30000, 30200), 31000, CMD, ["worker-0", "worker-4"], 30)
    for w in res.get("workers", []):
        print(f"--- {w['name']} ---")
        print((w.get("stdout") or "").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
