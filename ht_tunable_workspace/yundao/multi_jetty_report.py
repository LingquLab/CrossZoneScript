"""Summarize retained Multi-Jetty timing records without running any tests."""
import json
from pathlib import Path
import re
from statistics import median

root = Path.home() / "tilexr-validation"
cases = (
    ("original_ep8", "ht-4d37ae67-multi-jetty-ep8-1795859849", "gather-w8-t32-q32-a8"),
    ("fixture_sort_bs32", "ht-intra-fixture-order-1795967631", "t32"),
    ("fixture_sort_bs256", "ht-intra-fixture-order-1795967631", "t256"),
    ("candidate_bs32", "ht-intra-decode-1795965827", "gather-w64-t32-a8-q39"),
    ("candidate_bs256", "ht-intra-decode-1795965827", "gather-w64-t256-a4-q48"),
)

results = {}
for key, run, case in cases:
    logs = sorted((root / run / case).glob("rank-*.log"))
    if not logs:
        continue
    rows = [re.findall(r"latency_us=(\d+(?:\.\d+)?) .*?correctness=pass", path.read_text(errors="replace"))
            for path in logs]
    results[key] = {"ranks": len(rows), "completed": sum(map(len, rows))}
    if len(rows) != 8 or any(len(row) != 4 for row in rows):
        continue
    steady = [[float(value) for value in row[1:]] for row in rows]
    samples = [value for row in steady for value in row]
    results[key].update(min_us=min(samples), median_us=median(samples), max_us=max(samples),
                        slowest_by_round_us=[max(round_) for round_ in zip(*steady)])
print(json.dumps(results, separators=(",", ":")))
