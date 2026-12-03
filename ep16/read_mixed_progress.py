"""Read the case and build status of the current mixed-send run."""

from deploy import REMOTE_ROOT
import read_progress

read_progress.DEPLOYMENT = REMOTE_ROOT
read_progress.PROBE = r"""
from pathlib import Path
import json
import sys

root = Path(sys.argv[1])
jobs = sorted(root.glob("mixed-deploy-*"), key=lambda path: path.stat().st_mtime)
if not jobs:
    print(json.dumps({"deployment": None}))
    sys.exit()
job = jobs[-1]
out = job / "mixed-results"
evidence = {"deployment": str(job), "built": (job / "host-contract.log").is_file(),
            "cases": sorted(path.parent.parent.name for path in out.glob("mixed-*/performance/summary.json")),
            "profiles": sorted(path.parent.name for path in out.glob("mixed-*/profile_typical")
                               if len(list(path.glob("*.records"))) == 8)}
log = job / "mixed-results.log"
if log.is_file():
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 1500))
        evidence["tail"] = stream.read().decode(errors="replace").splitlines()[-3:]
print(json.dumps(evidence))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())
