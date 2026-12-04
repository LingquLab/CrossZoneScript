"""Read saved performance samples and the first observed rank failures."""
import read_progress

read_progress.DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-24ef327-a8dde2a7c6/ep16-results-c5aaf5599f"
read_progress.PROBE = r"""
import csv
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1])
original = root.parents[1] / "ep16-deploy-c2f5bbe4e6"
baseline = original / "ep16-recovery-b0b974467f"
legacy = root.parents[1] / "legacy-4d23834-98975183bc/ep16-results-1e92356a40"
manifest = json.loads((root / "manifest.json").read_text())
matched = json.loads((baseline / "manifest.json").read_text())
settings = ("cases", "shape", "warmup", "rounds", "cann_version", "driver_version",
            "cycles_per_us", "routes_sha256", "custom_order_sha256", "hosts")
delta = [key for key in settings if manifest.get(key) != matched.get(key)]

def summarize(run):
    summaries = {}
    for path in sorted(run.glob("EP16-*/summary.json")):
        data = json.loads(path.read_text())
        summaries[path.parent.name] = {
            key: [round(data[key]["median"], 3), round(data[key]["p95"], 3)]
            for key in ("kernel_us", "operator_us", "acl_us") if key in data
        }
        if run == root:
            rows = list(csv.DictReader((path.parent / "raw_rounds.csv").open()))
            observed = {(int(row["rank"]), int(row["round"])) for row in rows}
            expected = {(rank, round_id) for rank in range(16) for round_id in range(20)}
            assert len(rows) == len(expected) and observed == expected
            performance = path.parent / "performance"
            launches = json.loads((performance / "meta.json").read_text())
            assert launches["clock_align"] is True and launches["devices"] == list(range(8))
    return summaries

def read_status(run):
    performance = run / "EP16-chunk4096-reuse/performance"
    ranks = {}
    for rank in range(16):
        directory = performance / f"rank-{rank}"
        path = directory / "stdout.log"
        if not path.is_file():
            ranks[rank] = {"missing": True}
            continue
        lines = path.read_text(errors="replace").splitlines()
        rounds = [int(m.group(1)) for line in lines if (m := re.match(
            r"^world=16 rank=\d+ mode=pipeline round=(\d+)", line))]
        first = [line[:205] for line in lines if re.search(
            r"\[error\]|terminate called|what\(\)|segmentation|failed|507035|507011|timed out", line, re.I
        )]
        significant = [line[:220] for line in lines if re.search(
            r"clock-aligned stream synchronization|clock deadline allgather|507035|507011|device exception|killed",
            line, re.I
        )]
        ranks[rank] = {"rounds": len(rounds), "last": rounds[-1] if rounds else None,
                       "first": first[:1], "specific": significant[:1],
                       "captures": len(list(directory.glob("*.records")))}
    return ranks

print(json.dumps({"revision": manifest["commit"], "binary_sha256": manifest["binary_sha256"],
                  "condition_differences_vs_a0e240c": delta, "current": summarize(root),
                  "baseline_a0e240c": summarize(baseline), "baseline_4d23834": summarize(legacy),
                  "failed_ranks": read_status(root),
                  "previous_a0_failure": {str(rank): details for rank, details in read_status(
                      original / "ep16-results-ed3c349aae").items() if details.get("rounds", 0) < 25}}))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())
