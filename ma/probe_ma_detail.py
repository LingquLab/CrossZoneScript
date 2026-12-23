#!/usr/bin/env python3
"""Read-only check of urma_bench status on worker-1..3, /mnt/sfsturbo layout, and train.py startup config."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402

JOB_TEXT = r"""
作业ID
4f641ec7-305a-4eee-9f78-2b663351d044
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:32557
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 10.129.108.50
worker-1: 10.129.105.223
worker-2: 10.129.111.243
worker-3: 10.129.104.160
worker-8: 10.129.110.103
worker-9: 10.129.104.218
worker-10: 10.129.105.49
worker-11: 10.129.108.117
"""

PY_W0 = r"""
import json, subprocess

def run(c):
    p = subprocess.run(c, shell=True, capture_output=True, text=True, timeout=20)
    return p.stdout.strip()

out = {
    "sfs_tilexr": run("ls -la /mnt/sfsturbo/tilexr /mnt/sfsturbo/tilexr/workspaces /mnt/sfsturbo/tilexr/shared /mnt/sfsturbo/tilexr/shared/pkgs 2>/dev/null || true").splitlines()[:50],
    "sfs_match": run("ls /mnt/sfsturbo 2>/dev/null | grep -iE 'tile|mega|deep|cann|urma|admin|mego' | head -n 40").splitlines(),
    "tile_so": run("find /mnt/sfsturbo/tilexr /home/ma-user /root /usr/local -maxdepth 6 \\( -name 'libtile-comm.so' -o -name 'tilexr_udma_device.h' -o -name 'cann-9.3*' -o -name 'cann-9.2.3*' \\) 2>/dev/null | head -n 40").splitlines(),
    "gxx": run("which g++ g++-12 aarch64-linux-gnu-g++ 2>/dev/null; g++ --version 2>&1 | head -n 1").splitlines(),
    "train_startup": run("cat /home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/startup.json 2>/dev/null | head -c 1000"),
    "npu_procs": run("npu-smi info | awk '/Process id/{f=1;next} f' | head -n 12").splitlines(),
}
print("__DETAIL__" + json.dumps(out, ensure_ascii=False))
"""

PY_BUSY = r"""
import json, subprocess

def run(c):
    p = subprocess.run(c, shell=True, capture_output=True, text=True, timeout=15)
    return p.stdout.strip()

out = {
    "ps_urma": run("ps -eo pid,ppid,etime,cmd | grep -E 'urma_bench|train\\.py' | grep -v grep || true").splitlines()[:12],
    "npu_procs": run("npu-smi info | awk '/Process id/{f=1;next} f' | head -n 12").splitlines(),
}
print("__DETAIL__" + json.dumps(out, ensure_ascii=False))
"""


def b64_cmd(py_src: str) -> str:
    b = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def extract(res: dict) -> list[dict]:
    items = []
    for w in res.get("workers", []):
        e = {"name": w["name"], "ok": w.get("ok"), "rc": w.get("exit_code")}
        s = w.get("stdout") or ""
        idx = s.find("__DETAIL__")
        if idx >= 0:
            try:
                e["detail"] = json.loads(s[idx + 10:].splitlines()[0])
            except Exception:
                e["raw"] = s[-300:]
        else:
            e["raw"] = s[-300:]
            if w.get("stderr"):
                e["stderr"] = w["stderr"][-300:]
        items.append(e)
    return items


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    key_file = ma.find_private_key(parsed["key_pair"], [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if key_file is None:
        print(json.dumps({"error": "key not found"}))
        return 0
    r0 = ma.run_remote(parsed, key_file, (30000, 30200), 31000, exec_cmd=b64_cmd(PY_W0), selected_workers=["worker-0"], timeout=60)
    r1 = ma.run_remote(parsed, key_file, (30000, 30200), 31000, exec_cmd=b64_cmd(PY_BUSY), selected_workers=["worker-1", "worker-2", "worker-3"], timeout=60)
    print(clean_text(json.dumps({"w0": extract(r0), "w1_3": extract(r1)}, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
