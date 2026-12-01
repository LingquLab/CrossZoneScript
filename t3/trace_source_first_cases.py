"""Capture the current median case and compare both settings on the historical trace case."""
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tarfile

run = Path(sys.argv[1])
wait_seconds = sys.argv[2]
trace = run / "trace-followup"
fixture = run / "smoke-enabled" / "routes.bin"
matrix = json.loads((run / "results" / "report.json").read_text())
historical_case = "T3-intra2-reducers16-chunk1024-splits1-wait0"
binary = Path("src/moonep/combine_ht/tilexr_combine_ht_test")


def timings(case):
    return [case["summary"][metric]["max"][stat] for metric in ("kernel_us", "acl_us")
            for stat in ("median", "p95")]


def capture(case, setting, warmup, rounds):
    case_id = case["case_id"]
    output = trace / f"source-first-{setting}-{case_id}"
    args = [
        sys.executable, str(run / "retry_idle.py"), "tests/moonep_combine_ht/perf_suite/T3_intra_policy/run.py",
        "--binary", str(run / "build" / binary), "--profile-binary", str(trace / "build" / binary),
        "--cycles-per-us", "1000", "--profile-case", case_id, "--routes", str(fixture),
        "--server", "0", "--devices", *map(str, range(8)),
        "--case-timeout", "300", "--idle-timeout", wait_seconds, "--output", str(output),
        "--warmup", str(warmup), "--rounds", str(rounds),
    ]
    for key in ("intra_cores", "reducers", "chunk", "splits", "wait"):
        args.extend(("--" + key.replace("_", "-"), str(case[key])))
    subprocess.run(args, check=True, env={**os.environ, "TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST": str(setting)}, timeout=1200)
    capture_path = output / case_id / "profile_typical"
    trace_path = capture_path / f"{case_id}.perfetto.json"
    records = sorted(capture_path.glob("*.records"))
    if len(records) != 8 or any(not path.stat().st_size for path in records):
        raise ValueError("missing rank records")
    with (capture_path / "decoded_events.csv").open() as source:
        decoded = Counter(int(row["rank"]) for row in csv.DictReader(source))
    if set(decoded) != set(range(8)):
        raise ValueError("incomplete decoded rank set")
    perfetto = Counter(event["ph"] for event in json.loads(trace_path.read_text())["traceEvents"])
    report = json.loads((output / "report.json").read_text())
    if report["routes_sha256"] != matrix["routes_sha256"] or len(report["cases"]) != 1:
        raise ValueError("capture used a different route fixture or case set")
    with (output / "rank-times.csv").open() as source:
        observed = [(int(row["rank"]), int(row["round"])) for row in csv.DictReader(source)]
    if sorted(observed) != [(rank, round_id) for rank in range(8) for round_id in range(rounds)]:
        raise ValueError("incomplete rank samples")
    print(f"verified setting={setting} {case_id}", flush=True)
    return output, {"setting": setting, "case": case_id, "samples": len(observed), "timings_us": timings(report["cases"][0]),
                    "decoded_events": sum(decoded.values()), "trace_events": perfetto, "ranks": sorted(decoded),
                    "perfetto_bytes": trace_path.stat().st_size}


case_map = {case["case_id"]: case for case in matrix["cases"]}
if len(case_map) != 240 or matrix["rounds"] != 20 or matrix["warmup"] != 5:
    raise ValueError("benchmark matrix was incomplete")
midpoint = statistics.median(timings(case)[0] for case in case_map.values())
typical = min(case_map.values(), key=lambda case: abs(timings(case)[0] - midpoint))
selected = [capture(case_map[historical_case], 1, 5, 20), capture(case_map[historical_case], 0, 5, 20)]
if typical["case_id"] != historical_case:
    selected.append(capture(typical, 1, 0, 1))
archive = trace / "typical-traces.tar.gz"
with tarfile.open(archive, "w:gz") as output:
    for directory, item in selected:
        output.add(directory / item["case"] / "profile_typical",
                   arcname=f"{directory.name}/profile_typical")
        for name in ("report.json", "rank-times.csv"):
            output.add(directory / name, arcname=f"{directory.name}/{name}")
report = {
    "matrix_timing_columns": ["kernel_p50", "kernel_p95", "acl_p50", "acl_p95"],
    "cases": [[case_id, *[round(value, 4) for value in timings(case)]] for case_id, case in case_map.items()],
    "matrix_typical_case": typical["case_id"],
    "matrix_case_p50_median_us": midpoint,
    "same_case_as_previous_report": historical_case,
    "captures": [item for _, item in selected],
    "archive": {"bytes": archive.stat().st_size, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()},
}
with (trace / "summary.json").open("w") as output:
    json.dump(report, output, separators=(",", ":"))
