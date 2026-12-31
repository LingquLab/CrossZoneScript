#!/usr/bin/env python3
"""Stop 359c T3 orchestrator cleanly, release NPUs, and collect current progress."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 32364}
KEY_PAIR = "public_huabei3_fp8"
RUN_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_t3_t9_359c"


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    remote_py = f"""
import json, os, re, shutil, signal, subprocess, time
from pathlib import Path

rd = Path({RUN_DIR!r})
my_pid = os.getpid()
ppid = os.getppid()
targets = ("resume_t3_t9_orchestrator.py", "rank_worker.py", "tilexr_combine_ht_test")

def find_pids():
    ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True).stdout
    found = []
    for ln in ps.splitlines()[1:]:
        sp = ln.strip().split(None, 1)
        if len(sp) != 2 or not sp[0].isdigit():
            continue
        pid = int(sp[0])
        if pid in (my_pid, ppid):
            continue
        cmd = sp[1]
        if any(t in cmd for t in targets) and "python3 -c" not in cmd:
            found.append(pid)
    return found

killed = []
for sig in (signal.SIGTERM, signal.SIGKILL):
    pids = find_pids()
    if not pids:
        break
    for p in pids:
        try:
            os.kill(p, sig)
            killed.append([p, int(sig)])
        except OSError:
            pass
    time.sleep(2)

pid_str = (rd / "orchestrator.pid").read_text().strip() if (rd / "orchestrator.pid").is_file() else ""
alive = False
if pid_str.isdigit():
    try:
        os.kill(int(pid_str), 0)
        alive = True
    except OSError:
        alive = False

state = json.loads((rd / "state.json").read_text()) if (rd / "state.json").is_file() else {{}}
results = []
if (rd / "results.jsonl").is_file():
    for ln in (rd / "results.jsonl").read_text().splitlines():
        if ln.strip():
            o = json.loads(ln)
            results.append([
                o["suite"], o["case_id"], o.get("fuse_so", 0),
                o["kernel_us"]["median"], o["kernel_us"]["max"],
                o["acl_us"]["median"], o["acl_us"]["max"], o["elapsed_sec"],
            ])
failures = []
if (rd / "failures.jsonl").is_file():
    for ln in (rd / "failures.jsonl").read_text().splitlines():
        if ln.strip():
            failures.append(json.loads(ln))

npu_active_pids = -1
npu_smi = shutil.which("npu-smi") or "/usr/local/sbin/npu-smi"
if not os.path.exists(npu_smi):
    npu_smi = "/usr/local/bin/npu-smi"
if os.path.exists(npu_smi):
    try:
        npu_pids = set()
        for d in range(8):
            r = subprocess.run([npu_smi, "info", "-t", "proc-mem", "-i", str(d)], capture_output=True, text=True)
            for p in re.findall(r"Process id\\s*:\\s*(\\d+)", r.stdout):
                npu_pids.add(p)
        npu_active_pids = len(npu_pids)
    except Exception:
        npu_active_pids = -2

print(json.dumps({{
    "ok": True,
    "stopped": not alive,
    "pid": pid_str,
    "killed": killed,
    "npu_active_pids": npu_active_pids,
    "state": state,
    "results_count": len(results),
    "results": results,
    "failures": failures,
}}, ensure_ascii=False, separators=(",", ":")))
"""
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        f"python3 -c {shlex.quote(remote_py)}",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
    if lines:
        print(lines[-1])
        return 0
    print(json.dumps({"ok": False, "rc": r.returncode, "out": r.stdout[-1000:], "err": r.stderr[-1000:]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
