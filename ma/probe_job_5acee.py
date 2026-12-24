#!/usr/bin/env python3
"""Read-only probe of ModelArts 16-node job 5acee339: discover sshd ports, supernode IDs,
NPU idle status across all 16 workers, and verify /mnt/sfsturbo/tilexr availability."""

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
5acee339-e84d-4c74-a5dc-baad80abed7e
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:30360
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 10.129.109.130
worker-1: 10.129.108.166
worker-2: 10.129.106.122
worker-3: 10.129.109.41
worker-4: 10.129.111.240
worker-5: 10.129.107.4
worker-6: 10.129.104.99
worker-7: 10.129.111.97
worker-8: 10.129.105.49
worker-9: 10.129.104.218
worker-10: 10.129.110.103
worker-11: 10.129.108.117
worker-12: 10.129.104.52
worker-13: 10.129.110.113
worker-14: 10.129.107.191
worker-15: 10.129.110.244
"""

PROBE_PY = r"""
import glob, json, os, re, subprocess

def run(c, t=15):
    try:
        p = subprocess.run(c, shell=True, capture_output=True, text=True, timeout=t)
        return p.returncode, p.stdout.strip()
    except Exception as e:
        return -1, str(e)

_, smi = run("npu-smi info")
busy = []
in_p = False
for ln in smi.splitlines():
    if "Process id" in ln:
        in_p = True
        continue
    if in_p:
        s = ln.strip()
        if not s or s.startswith("+") or s.startswith("=") or "No running processes" in s:
            continue
        busy.append(s[:100])

_, topo = run("hccn_tool -i 0 -super_pod_info -g 2>/dev/null || npu-smi info -t board -i 0 2>/dev/null | grep -iE 'super|pod|chassis|slot' || true")
pod_id = ""
m = re.search(r"super_pod_id\s*[:=]\s*(\S+)", topo, re.I)
if m:
    pod_id = m.group(1)
elif topo:
    pod_id = " ".join(topo.splitlines()[:2])[:80]

info = {
    "host": os.uname().nodename,
    "npus": len(glob.glob("/dev/davinci[0-9]*")),
    "idle": len(busy) == 0,
    "busy": busy[:4],
    "pod": pod_id,
    "sfs_ok": os.path.isdir("/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"),
    "repo_ok": os.path.isdir("/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-split32"),
    "cann": os.path.exists("/usr/local/Ascend/ascend-toolkit/set_env.sh"),
}
print("__P__" + json.dumps(info, ensure_ascii=False))
"""


def b64_cmd(py_src: str) -> str:
    b = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    return f"python3 -c 'import base64; exec(base64.b64decode(\"{b}\").decode())'"


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    extra_dirs = [Path.home() / ".ssh", Path.home(), Path.cwd()]
    key_file = ma.find_private_key(parsed["key_pair"], extra_dirs)
    if key_file is None:
        # Fallback: try any .pem key in ~/.ssh
        pems = sorted((Path.home() / ".ssh").glob("*.pem"))
        key_file = pems[0] if pems else None
    if key_file is None:
        print(json.dumps({"ok": False, "error": "no private key found"}))
        return 1

    res = ma.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=(30000, 30200),
        fallback_end=31000,
        exec_cmd=b64_cmd(PROBE_PY),
        selected_workers=[f"worker-{i}" for i in range(16)],
        timeout=90,
    )
    rows = []
    for w in res.get("workers", []):
        row = {
            "name": w.get("name"),
            "ip": w.get("ssh_target") or w.get("ip"),
            "port": w.get("ssh_port"),
            "ok": w.get("ok"),
            "rc": w.get("exit_code"),
        }
        out = w.get("stdout") or ""
        idx = out.find("__P__")
        if idx >= 0:
            try:
                row.update(json.loads(out[idx + 5:].splitlines()[0]))
            except Exception:
                row["raw"] = out[-200:]
        else:
            row["err"] = ((w.get("stderr") or "") + " " + out)[-200:].strip()
        rows.append(row)

    print(clean_text(json.dumps({"ok": True, "key": key_file.name, "workers": rows}, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
