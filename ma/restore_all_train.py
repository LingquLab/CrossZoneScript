#!/usr/bin/env python3
"""Ensure train.py keepalive (8 processes per worker) is running on worker-0..11."""
import base64, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw

TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
ALL_12 = [f"worker-{i}" for i in range(12)]

RESTORE_NODE_PY = f"""
import json, os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
TRAIN_DIR = {TRAIN_DIR!r}
TRAIN_BIN = {TRAIN_BIN!r}
killed = 0
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if argv and ("urma_bench" in argv[0] or "run_dispatch.py" in " ".join(argv)):
            os.kill(pid, signal.SIGKILL)
            killed += 1
    except Exception:
        pass
if killed:
    time.sleep(1.0)
def alive_devs():
    found = set()
    for s in os.listdir("/proc"):
        if not s.isdigit(): continue
        try:
            raw = open(f"/proc/{{s}}/cmdline", "rb").read()
            argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
            if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
                found.add(int(argv[2]))
        except Exception:
            pass
    return sorted(found)
before = alive_devs()
started = 0
for dev in range(8):
    if dev in before: continue
    log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
    with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
        subprocess.Popen([TRAIN_BIN, TRAIN_PY, str(dev), "43200"], cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    started += 1
if started:
    time.sleep(3.5)
after = alive_devs()
print("__RESTORE__" + json.dumps({{"ok": len(after) == 8, "before": len(before), "started": started, "after": len(after), "killed_bench": killed}}))
"""


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    port_range = mw.parse_port_range("30000:30200")

    b64 = base64.b64encode(RESTORE_NODE_PY.encode()).decode("ascii")
    cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
    res = mw.run_remote(
        parsed=parsed, key_file=key_file, port_range=port_range, fallback_end=31000,
        exec_cmd=cmd, selected_workers=ALL_12, timeout=90,
    )
    all_ok = True
    parts = []
    for w in res.get("workers", []):
        info = None
        for ln in (w.get("stdout") or "").splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        ok = bool(info and info.get("ok"))
        if not ok:
            all_ok = False
        parts.append(f"{w['name']}:before={info.get('before') if info else '?'}/after={info.get('after') if info else '?'}")
    print(f"ALL_OK={all_ok} " + " ".join(parts))
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
