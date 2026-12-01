"""Validate T3 samples and record the layout probe and measurement archive."""
import csv
import hashlib
import json
from pathlib import Path


def results(directory, cases, warmup, rounds):
    report = json.loads((Path(directory) / "report.json").read_text())
    case_ids = {case["case_id"] for case in report["cases"]}
    if len(case_ids) != cases or report["warmup"] != warmup or report["rounds"] != rounds:
        raise ValueError(f"unexpected case set or round count in {directory}")
    with (Path(directory) / "rank-times.csv").open() as source:
        rows = list(csv.DictReader(source))
    keys = {(row["case_id"], int(row["rank"]), int(row["round"])) for row in rows}
    expected = {(case, rank, round_id) for case in case_ids for rank in range(8) for round_id in range(rounds)}
    if keys != expected or len(rows) != len(expected):
        raise ValueError(f"missing or duplicate rank samples in {directory}")
    return report, len(rows)


default, default_count = results("smoke-default", 1, 0, 1)
enabled, enabled_count = results("smoke-enabled", 1, 0, 1)
matrix, sample_count = results("results", 240, 5, 20)
if len({r["routes_sha256"] for r in (default, enabled, matrix)}) != 1:
    raise ValueError("route fixture mismatch")
layout = [list(map(int, line.split())) for line in Path("layout.txt").read_text().splitlines()]
best = min(matrix["cases"], key=lambda case: case["summary"]["kernel_us"]["max"]["median"])
kernel = best["summary"]["kernel_us"]["max"]
archive = Path("measurements.tar.gz")
summary = {
    "layout_reserved_and_groups": dict(zip(("unset", "1", "0"), layout)),
    "smoke_samples": {"unset": default_count, "1": enabled_count},
    "full_matrix_local_source_first": 1,
    "cases": len(matrix["cases"]),
    "samples": sample_count,
    "routes_sha256": matrix["routes_sha256"],
    "devices": matrix["devices"],
    "cann": Path(matrix["cann_path"]).name,
    "fastest_kernel_case": best["case_id"],
    "fastest_kernel_p50_us": kernel["median"],
    "fastest_kernel_p95_us": kernel["p95"],
    "archives": {archive.name: {"bytes": archive.stat().st_size,
                                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}},
}
Path("summary.json").write_text(json.dumps(summary, separators=(",", ":")))
