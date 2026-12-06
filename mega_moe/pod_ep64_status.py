#!/usr/bin/env python3
"""读取八台 Pod 的 64 张 NPU 当前进程占用。"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect

REMOTE = r"""
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

def check(device):
    try:
        p = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                           capture_output=True,text=True,timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    target = re.search(r'^\s*NPU ID\s*:\s*' + str(device) + r'[ \t]*$', p.stdout, re.M)
    if p.returncode or p.stderr or not target:
        return 'unknown'
    empty = 'No process in device.' in p.stdout
    found = bool(re.search(r'Process id\s*:',p.stdout,re.I))
    return 'idle' if empty and not found else 'busy' if found and not empty else 'unknown'

with ThreadPoolExecutor(max_workers=4) as pool:
    print(json.dumps(list(pool.map(check,range(8)))))
"""


def probe(index):
    report = {"pod": index, "cards": ["unknown"] * 8}
    try:
        with connect(index) as client:
            command = shlex.join(["timeout", "-k", "3", "22", "python3", "-c", REMOTE])
            stdin, out, err = client.exec_command(command, timeout=30)
            stdin.close()
            raw, errors = out.read(4096), err.read(2048)
            if errors or out.channel.recv_exit_status() != 0:
                report["error"] = "remote_probe_failed"
                return report
            cards = json.loads(raw)
            if len(cards) != 8 or any(state not in ("idle", "busy", "unknown") for state in cards):
                report["error"] = "invalid_device_status"
                return report
            report["cards"] = cards
    except Exception as exc:
        report["error"] = type(exc).__name__
    return report


def main():
    logging.disable(logging.CRITICAL)
    (Path.cwd() / "urma-bench").mkdir(exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        pods = list(pool.map(probe, range(8)))
    counts = Counter(state for row in pods for state in row["cards"])
    print(json.dumps({"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "counts": {state: counts[state] for state in ("idle", "busy", "unknown")},
                      "pods": pods}))


if __name__ == "__main__":
    main()
