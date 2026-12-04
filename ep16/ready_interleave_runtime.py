"""Locate the runtime registration or launch error for the saved one-round reproduction."""
import read_progress

read_progress.DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-0012a68-45a8894cba"
read_progress.PROBE = r"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys

candidate = Path(sys.argv[1])
baseline = candidate.with_name("sleepat-24ef327-a8dde2a7c6")
ranklog = candidate / "ep16-one-round-d137ee3009/rank-0/stdout.log"
timestamp = re.compile(r"(\d{4}-\d{2}-\d{2})[ T-](\d{2}:\d{2}:\d{2})")

def time_in(line):
    match = timestamp.search(line)
    return datetime.fromisoformat("T".join(match.groups())) if match else None

tokens = [time_in(line) for line in ranklog.read_text(errors="replace").splitlines()]
stamps = [value for value in tokens if value is not None]
lo, hi = min(stamps) - timedelta(seconds=4), max(stamps) + timedelta(seconds=20)
dirs = [Path.home() / "ascend/log/run/plog", Path("/var/log/npu/plog")]
log_root = os.environ.get("ASCEND_PROCESS_LOG_PATH")
if log_root:
    dirs += [Path(log_root), Path(log_root) / "run/plog"]
logs = set()
for directory in dirs:
    logs.update(path for path in directory.glob("plog*.log*") if path.is_file())
files = sorted(logs, key=lambda path: path.stat().st_mtime, reverse=True)
files = [path for path in files if lo.timestamp() <= path.stat().st_mtime <= hi.timestamp() + 120][:32]
api = re.compile(r"DevBinaryRegister|FunctionRegister|KernelLaunchWithFlag|RTS.*(register|kernel|aicore)|"
                 r"\[ERROR\].*(ELF|binary|stack|overflow|symbol|UB size|aicore|\.text|\.bss)", re.I)
matches = []
for path in files:
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - (2 << 20)))
        lines = stream.read(2 << 20).decode(errors="replace").splitlines()
    for line in lines:
        when = time_in(line)
        if when is not None and lo <= when <= hi and api.search(line):
            clean = re.sub(r"[\x00-\x1f\x7f]", " ", line)
            matches.append((when.isoformat(timespec="seconds"), path.name, clean[:360]))
    if len(matches) > 180:
        break

def object_info(root):
    targets = sorted(root.joinpath("build").rglob("tilexr_ep_combine_ht_pipeline_kernel.o"))
    signatures = {}
    for path in targets[:4]:
        table = subprocess.run(["readelf", "-Ws", str(path)], capture_output=True, text=True, timeout=5, check=True)
        entries = [line.split()[2:8] for line in table.stdout.splitlines()
                   if re.search(r"tilexr_ep_combine_ht_pipeline_(kernel|timing_kernel|fence)$", line)]
        signatures[str(path.relative_to(root))] = {"bytes": path.stat().st_size, "symbols": entries}
    return signatures

print(json.dumps({
    "repro_range": [lo.isoformat(timespec="seconds"), hi.isoformat(timespec="seconds")],
    "matched_logs": len(files), "plog": sorted(set(matches))[:16],
    "baseline_elf": object_info(baseline), "candidate_elf": object_info(candidate),
}))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main(timeout=40))
