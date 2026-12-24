#!/usr/bin/env python3
"""Read-only check: inspect non-train.py NPU processes across TOUCH_8 workers."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

TOUCH_8 = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")
    py = """
import json, os, subprocess
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
train, foreign = [], []
for pid in pids:
    cmd = ""
    try:
        argv = [a.decode("utf-8", "replace") for a in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\\x00") if a]
        cmd = " ".join(argv)[:70]
        if any(os.path.basename(a) == "train.py" for a in argv):
            train.append(pid)
        else:
            foreign.append({"pid": pid, "cmd": cmd})
    except Exception:
        foreign.append({"pid": pid, "cmd": "?"})
print(json.dumps({"train": len(train), "foreign": foreign}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'",
        selected_workers=TOUCH_8, timeout=45,
    )
    all_idle = True
    lines = []
    for w in res.get("workers") or []:
        out = (w.get("stdout") or "").strip().splitlines()
        info = json.loads(out[-1]) if out else {"train": -1, "foreign": [{"pid": -1, "cmd": "err"}]}
        if info["foreign"]:
            all_idle = False
        lines.append(f"{w['name']}: train={info['train']} foreign={info['foreign']}")
    print(f"ALL_IDLE={all_idle}")
    for ln in lines:
        print(ln)


if __name__ == "__main__":
    main()
