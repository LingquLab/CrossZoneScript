"""Watch alternate hosts for eight idle devices while tracking the primary T3 run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import time

from watch import poll

DEVICE_PROBE = r'''
from concurrent.futures import ThreadPoolExecutor
import json
import re
import subprocess

def check(device):
    try:
        result = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                                capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if result.returncode or not re.search(rf"NPU ID\s*:\s*{device}(?:\s|$)", result.stdout):
        return "unknown"
    return "busy" if re.search(r"Process id\s*:", result.stdout) else "idle"

with ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(check, range(8)))))
'''


def check_host(host):
    args = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=7", host, "python3 -"]
    try:
        result = subprocess.run(args, input=DEVICE_PROBE.encode(), capture_output=True, timeout=16)
    except subprocess.TimeoutExpired:
        return {"ssh_exit": None, "all_idle": False}
    if result.returncode:
        return {"ssh_exit": result.returncode, "all_idle": False}
    devices = json.loads(result.stdout)
    return {"devices": devices, "all_idle": devices == ["idle"] * 8}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text())
    host, run, alternates = args["host"], args["run"], args["alternates"]
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", name) for name in [host, *alternates]):
        raise ValueError("invalid SSH alias")
    if not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", run):
        raise ValueError("invalid run directory")
    deadline = time.monotonic() + int(args["wait_seconds"])
    with ThreadPoolExecutor(max_workers=1 + len(alternates)) as pool:
        while True:
            primary = pool.submit(poll, host, run, False)
            backups = dict(zip(alternates, pool.map(check_host, alternates)))
            state = primary.result()
            terminal = any(" rc=" in line for line in state.get("stages", []))
            if (terminal or state.get("errors") or state.get("completed")
                    or any(snapshot["all_idle"] for snapshot in backups.values())
                    or time.monotonic() >= deadline):
                print(json.dumps({"primary": state, "alternatives": backups}))
                return
            time.sleep(min(45, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    main()
