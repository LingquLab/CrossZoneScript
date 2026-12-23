#!/usr/bin/env python3
"""Read-only check of NPU processes and train.py status on DUAL_POD (worker-0..3, 8..11)."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

DUAL_8 = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"

NODE_PY = f"""
import json, os, subprocess
TRAIN_PY = {TRAIN_PY!r}
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
npu_pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
train_cnt = 0
others = []
for pid in npu_pids:
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        cmd = " ".join(a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a)
    except Exception:
        cmd = "<unreadable>"
    if TRAIN_PY in cmd:
        train_cnt += 1
    else:
        others.append({{"pid": pid, "cmd": cmd[:120]}})
print("__NPU__" + json.dumps({{"train_cnt": train_cnt, "npu_cnt": len(npu_pids), "others": others}}, ensure_ascii=False))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    b64 = base64.b64encode(NODE_PY.encode()).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=cmd, selected_workers=DUAL_8, timeout=60,
    )
    for w in res.get("workers", []):
        info = None
        for ln in (w.get("stdout") or "").splitlines():
            if "__NPU__" in ln:
                info = json.loads(ln.split("__NPU__", 1)[1])
        print(f"{w['name']}: {json.dumps(info, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
