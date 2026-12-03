"""Read the two new EP16 result directories and the Bridge receipt."""

import contextlib
import io
import json
from pathlib import Path

from deploy import REMOTE_ROOT
import read_progress

read_progress.DEPLOYMENT = REMOTE_ROOT
read_progress.PROBE = r"""
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
previous = {"4d23834": ("legacy-4d23834-98975183bc", "ep16-results-5982efeba7"),
            "a0e240c": ("ep16-deploy-c2f5bbe4e6", "ep16-results-78d93d6cde")}
summary = {}
for revision, (home, baseline) in previous.items():
    logs = sorted((root / home).glob("ep16-results-*.log"), key=lambda path: path.stat().st_mtime)
    logs = [log for log in logs if log.stem != baseline and log.stat().st_mtime > (root / home / (baseline + ".log")).stat().st_mtime]
    if not logs:
        summary[revision] = {"new_run_found": False}
        continue
    log = logs[-1]
    output = log.with_suffix("")
    result = {"output": str(output), "cases": [], "profiles": [], "active": {}}
    for case in sorted(output.glob("EP16-*")):
        if (case / "summary.json").is_file():
            result["cases"].append(case.name)
        else:
            rank0 = case / "performance/rank-0"
            result["active"][case.name] = len(list(rank0.glob("*.records")))
        if (case / "profile_typical/phase_metrics.json").is_file():
            result["profiles"].append(case.name)
    summary[revision] = result
print(json.dumps(summary))
"""

if __name__ == "__main__":
    execution = Path.cwd() / "runs/ep16-retest-4d-a0/1/execution"
    path = execution / "execution.json"
    receipt = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    report = {"bridge_status": receipt.get("status"), "exit_code": receipt.get("exit_code")}
    with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()) as errors:
        status = read_progress.main()
    lines = [line for line in output.getvalue().splitlines() if line.startswith("{")]
    if not status and lines:
        report["retests"] = json.loads(lines[-1])
    else:
        report["host_probe"] = "failed"
    print(json.dumps(report))
