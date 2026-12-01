"""Read validated T3 cases from a stopped run and stream a checksummed archive."""
from collections import defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics
import sys
import tarfile


root = Path.home() / ".cache" / sys.argv[1]
results = root / "results"
manifest = json.loads((results / "manifest.json").read_text())
cases = json.loads((results / "cases.json").read_text())["cases"]
case_pattern = r"T3-intra[248]-reducers(?:8|16|24|32)-chunk(?:256|512|1024|2048|4096)-splits[124]-wait[01]"
if manifest["devices"] != list(range(8)) or manifest["warmup"] != 5 or manifest["rounds"] != 20:
    raise ValueError("unexpected devices or sample counts")
if not re.fullmatch(r"[0-9a-f]{64}", manifest["routes_sha256"]):
    raise ValueError("invalid route digest")
fixture = root / "smoke-enabled" / "routes.bin"
if hashlib.sha256(fixture.read_bytes()).hexdigest() != manifest["routes_sha256"]:
    raise ValueError("route checksum mismatch")

case_params = {case["case_id"]: case for case in cases}
markers = re.findall(r"^completed (" + case_pattern + r")$", (root / "suite.log").read_text(), re.M)
if len(set(markers)) != len(markers) or not set(markers) <= case_params.keys():
    raise ValueError("invalid completion markers")
if not markers or len(case_params) != 240:
    raise ValueError("unexpected matrix")
with (results / "rank-times.csv").open(newline="") as source:
    reader = csv.DictReader(source)
    columns = reader.fieldnames
    rows = defaultdict(list)
    for row in reader:
        if row["case_id"] in case_params:
            rows[row["case_id"]].append(row)

expected = {(round_id, rank) for round_id in range(20) for rank in range(8)}
measurements = []
archived_rows = []
for case in markers:
    samples = rows[case]
    indexed = {(int(row["round"]), int(row["rank"])): row for row in samples}
    if len(samples) != len(expected) or indexed.keys() != expected:
        raise ValueError(f"incomplete or duplicate rows for {case}")
    for (round_id, rank), row in indexed.items():
        if int(row["device"]) != rank or int(row["server"]) != 0 or int(row["iteration"]) != round_id + 5:
            raise ValueError(f"rank metadata mismatch for {case}")
    summary = json.loads((results / case / "summary.json").read_text())
    timings = []
    for column in ("kernel_us", "acl_us"):
        durations = [float(row[column]) for row in samples]
        if not all(math.isfinite(value) and value > 0 for value in durations):
            raise ValueError(f"invalid {column} for {case}")
        per_round = sorted(max(float(indexed[round_id, rank][column]) for rank in range(8))
                           for round_id in range(20))
        result = (statistics.median(per_round), per_round[18])
        saved = summary[column]["max"]
        if result != (saved["median"], saved["p95"]):
            raise ValueError(f"summary mismatch for {case}")
        timings.extend(round(value, 4) for value in result)
    measurements.append([case, *timings])
    archived_rows.extend(samples)

layout = [list(map(int, line.split())) for line in (root / "layout.txt").read_text().splitlines()]
if layout != [[1, 5], [1, 5], [0, 4]]:
    raise ValueError("layout probe mismatch")
started = sorted(path.name for path in results.iterdir()
                 if path.is_dir() and re.fullmatch(case_pattern, path.name))
cann_path = Path(manifest["cann_path"])
driver = re.search(r"(?m)^Version\s*=\s*([A-Za-z0-9._-]+)", manifest["driver_version"] or "")
report = {
    "cann": cann_path.name,
    "driver": driver[1] if driver else None,
    "samples": len(archived_rows),
    "planned_cases": len(case_params),
    "started_without_marker": sorted(set(started) - set(markers)),
    "last_completed": markers[-1],
    "routes_sha256": manifest["routes_sha256"],
    "layout_reserved_and_groups": dict(zip(("unset", "1", "0"), layout)),
    "cases": measurements,
}

filtered = io.StringIO(newline="")
writer = csv.DictWriter(filtered, fieldnames=columns)
writer.writeheader()
writer.writerows(archived_rows)
payload = io.BytesIO()
with tarfile.open(fileobj=payload, mode="w:gz") as archive:
    for name, content in (("rank-times.csv", filtered.getvalue()), ("summary.json", json.dumps(report))):
        data = content.encode("utf-8")
        entry = tarfile.TarInfo(name)
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))
    archive.add(results / "manifest.json", arcname="manifest.json")
    archive.add(fixture, arcname="routes.bin")
data = payload.getvalue()
sys.stdout.buffer.write(hashlib.sha256(data).hexdigest().encode("ascii") + b"\n" + data)
