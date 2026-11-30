"""Read T3 progress until a case count, terminal status or polling deadline."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time

REMOTE = r'''
python3 - "$1" <<'REMOTE_PYTHON'
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys

stages = Path("status.log").read_text().splitlines()[-6:]
log = Path("suite.log")
lines = log.read_text(errors="replace").splitlines() if log.exists() else []
complete = [line.removeprefix("completed ") for line in lines if line.startswith("completed T3-")]
errors = [line[:350] for line in lines[-25:] if re.match(r"^(?:ValueError|FileNotFoundError|ModuleNotFoundError|KeyError|TimeoutError|RuntimeError|OSError):", line)]
started = sum(1 for _ in Path("results").glob("T3-*/server-0/rank-*.log"))
result = {
    "stages": stages,
    "completed": len(complete),
    "last_completed": complete[-1] if complete else None,
    "rank_logs": started,
    "errors": errors,
    "matrix_ready": Path("results/report.json").is_file(),
    "summary_ready": Path("summary.json").is_file(),
}
if sys.argv[1] == "1" and not started and not errors and any(line.startswith("suite ") for line in stages):
    def status(device):
        try:
            run = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                                 capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        if run.returncode or not re.search(rf"NPU ID\s*:\s*{device}(?:\s|$)", run.stdout):
            return "unknown"
        return "busy" if re.search(r"Process id\s*:", run.stdout) else "idle"
    with ThreadPoolExecutor(max_workers=8) as workers:
        result["device_status"] = list(workers.map(status, range(8)))
print(json.dumps(result))
REMOTE_PYTHON
'''


def poll(host, run, check_devices):
    command = f'cd "$HOME/.cache/{run}" && bash -s -- {int(check_devices)}'
    try:
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=7", host, command],
                                input=REMOTE.encode(), capture_output=True, timeout=18)
    except subprocess.TimeoutExpired:
        return {"ssh_exit": None}
    if result.returncode:
        return {"ssh_exit": result.returncode}
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text())
    host, run = args["host"], args["run"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", host) or not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", run):
        raise ValueError("invalid SSH alias or run directory")
    expected = int(args["completed"])
    deadline = time.monotonic() + int(args["wait_seconds"])
    while True:
        last_poll = time.monotonic() >= deadline
        result = poll(host, run, last_poll)
        terminal = any(" rc=" in line for line in result.get("stages", []))
        if last_poll or terminal or result.get("errors") or result.get("completed", -1) >= expected:
            print(json.dumps(result))
            return
        time.sleep(min(45, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    main()
