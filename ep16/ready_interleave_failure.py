"""Inspect the saved ready interleave measurement without launching another job."""
import read_progress

read_progress.DEPLOYMENT = (
    "/var/tmp/tilexr-ep16-1fe52041/sleepat-0012a68-45a8894cba/ep16-results-451f331bb6"
)
read_progress.PROBE = r"""
import collections
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
case = root / "EP16-chunk512-pipeline/performance"
run = json.loads((case / "meta.json").read_text())
manifest = json.loads((root / "manifest.json").read_text())
signatures = re.compile(
    r"error|fail|abort|time.?out|exception|output mismatch|507\d+|SIG[A-Z]+|Killed|"
    r"completed|exit code|exception|application|memory|profiling|gateway status|"
    r"Pipeline Fence|final status", re.I
)

def tail(file, limit=24000):
    if not file.is_file():
        return []
    with file.open("rb") as stream:
        stream.seek(max(0, file.stat().st_size - limit))
        return stream.read(limit).decode(errors="replace").splitlines()

def clean(line):
    return re.sub(r"[\x00-\x1f\x7f]", " ", line)[:220]

ranks = {}
for rank in range(16):
    directory = case / f"rank-{rank}"
    path = directory / "stdout.log"
    lines = tail(path)
    details = {
        "records": len(list(directory.glob("capture.rank*.records"))),
        "rounds": sum(" correctness=pass" in line for line in lines),
        "log_bytes": path.stat().st_size if path.is_file() else None,
        "task_csvs": len(list(directory.glob("msprof/**/op_summary*.csv"))),
        "profiler_outputs": len(list(directory.glob("msprof/PROF_*"))),
    }
    candidates = [clean(line) for line in lines if signatures.search(line)]
    details["messages"] = list(dict.fromkeys([*candidates[:2], *candidates[-2:]]))
    if rank == 0:
        details["first_lines"] = [clean(line) for line in lines[:3]]
        details["last_lines"] = [clean(line) for line in lines[-4:]]
        details["clock_generations"] = len(list(directory.glob("capture.clock/rank0/clock_sync_generation*.json")))
        details["profiler_files"] = collections.Counter(
            p.suffix for p in list(directory.glob("msprof/**/*"))[:2400] if p.is_file()
        )
    ranks[rank] = details
print(json.dumps({
    "revision": manifest["commit"], "sha256": manifest["binary_sha256"], "output": str(root),
    "clock_align": run["clock_align"], "iterations": run["iterations"],
    "launcher_tail": [clean(line) for line in tail(case / "launcher.log")[-6:]],
    "ranks": ranks,
}))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())
