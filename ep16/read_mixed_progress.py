"""Read the case and build status of the current mixed-send run."""

from deploy import REMOTE_ROOT
import read_progress

read_progress.DEPLOYMENT = REMOTE_ROOT
read_progress.PROBE = r"""
from pathlib import Path
import csv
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
if len(evidence["cases"]) == 3 and len(evidence["profiles"]) == 3:
    manifest = json.loads((out / "manifest.json").read_text())
    evidence["revision"] = (job / "revision.txt").read_text().strip()
    evidence["config"] = {key: manifest[key] for key in ("bytes_per_rank", "wqe_bytes", "weights", "warmup", "rounds")}
    evidence["medians_gb_s_per_rank"] = {}
    evidence["rank_samples"] = {}
    expected = {(rank, round_id) for rank in range(8) for round_id in range(20)}
    for case in evidence["cases"]:
        perf = out / case / "performance"
        summary = json.loads((perf / "summary.json").read_text())
        with (perf / "raw_rounds.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        if len(rows) != len(expected) or {(int(row["rank"]), int(row["round"])) for row in rows} != expected:
            raise ValueError(f"incomplete rank samples: {case}")
        evidence["medians_gb_s_per_rank"][case] = summary["median_gbps_per_rank"]
        evidence["rank_samples"][case] = len(rows)
print(json.dumps(evidence))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())
