"""Read saved results and locate the incomplete rank-zero measurement."""

from deploy import REMOTE_ROOT
import read_progress

read_progress.DEPLOYMENT = REMOTE_ROOT
read_progress.PROBE = r"""
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
runs = {
    "4d23834": root / "legacy-4d23834-98975183bc/ep16-results-1e92356a40",
    "a0e240c": root / "ep16-deploy-c2f5bbe4e6/ep16-results-ed3c349aae",
}
results = {}
for revision, run in runs.items():
    results[revision] = {
        case.parent.name: round(json.loads(case.read_text())["kernel_us"]["median"], 3)
        for case in sorted(run.glob("EP16-*/summary.json"))
    }
performance = runs["a0e240c"] / "EP16-chunk4096-reuse/performance"
ranks = {}
for rank in range(16):
    directory = performance / f"rank-{rank}"
    path = directory / "stdout.log"
    if not path.is_file():
        ranks[rank] = {"missing": True}
        continue
    text = path.read_text(errors="replace")
    matches = [line for line in text.splitlines() if re.search(
        r"exception|warning|failed|fatal|segmentation|killed|timeout|OpName|exported|507035|return code", line, re.I
    )]
    rounds = re.findall(r"^world=16 rank=\d+ mode=pipeline round=(\d+)", text, re.M)
    ranks[rank] = {"logged": len(rounds), "last": rounds[-1] if rounds else None,
                   "captures": len(list(directory.glob("*.records")))}
    if rank == 0:
        ranks[rank]["diagnostic"] = [line[:250] for line in matches[-8:]]
launcher = (performance / "launcher.log").read_text(errors="replace")
errors = [line[:180] for line in launcher.splitlines()
          if re.search(r"error|killed|abort|timeout|failed|terminated", line, re.I)][-5:]
print(json.dumps({"medians_us": results, "missed_case": ranks, "launcher": errors}))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())
