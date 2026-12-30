#!/usr/bin/env python3
"""Read-only probe of 16-node ModelArts job e2183165-fefb-4cc7-b433-e8600ecf10c1."""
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
import re, subprocess
out = subprocess.check_output(['npu-smi', 'info'], text=True, stderr=subprocess.DEVNULL)
pids = sorted(set(re.findall(r'^\|\s*\d+\s+\|\s*(\d+)\s+\|', out, re.M)))
cmds = []
for p in pids[:4]:
    try:
        cmds.append(open(f'/proc/{p}/cmdline', 'rb').read().replace(b'\x00', b' ').decode('utf-8', 'replace').strip()[:70])
    except Exception:
        cmds.append(p)
ip = subprocess.check_output(['hostname', '-I'], text=True).split()[0]
sp = 'na'
try:
    b = subprocess.check_output(['npu-smi', 'info', '-t', 'board', '-i', '0'], text=True, stderr=subprocess.DEVNULL)
    m = re.search(r'(?:SuperPod|Chassis|Frame)\s*ID\s*:\s*(\S+)', b, re.I)
    sp = m.group(1) if m else 'na'
except Exception:
    pass
print(f"ip={ip} sp={sp} busy={len(pids)}/8 proc={';'.join(cmds) if cmds else 'none'}")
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
    compact = {
        "ma_job_name": res.get("ma_job_name"),
        "shared_nfs_mounts": res.get("shared_nfs_mounts"),
        "worker_count": res.get("worker_count"),
        "all_ok": res.get("all_ok"),
        "workers": [
            {
                "name": w.get("name"),
                "ssh_target": w.get("ssh_target"),
                "ssh_port": w.get("ssh_port"),
                "ok": w.get("ok"),
                "rc": w.get("exit_code"),
                "out": (w.get("stdout") or "").strip(),
                "err": (w.get("stderr") or "").strip()[-160:] if not w.get("ok") else "",
            }
            for w in res.get("workers", [])
        ],
    }
    print(json.dumps(compact, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
