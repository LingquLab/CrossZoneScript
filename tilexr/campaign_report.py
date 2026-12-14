"""Verify the campaign ledger and aggregate the selected per-case timing records."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import sys


EXPECTED = {"T1": 20, "T2": 20, "T3": 240, "T4": 54, "T5": 27,
            "T6": 36, "T7a": 42, "T7b": 7, "T8": 16, "T9": 8}
LOCAL = {"T1", "T2", "T3", "T7a"}
OPERATOR = {"T6", "T7b", "T8", "T9"}


def case_medians(directory, suite, msprof=False, acl_p95=False):
    ranks = 8 if suite in LOCAL else 64
    fields = ["acl_us", "operator_us"] if suite in OPERATOR else ["acl_us"]
    if msprof:
        fields.append("kernel_us")
    slowest = {field: [0.0] * 20 for field in fields}
    seen = set()
    with (directory / "raw_rounds.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            rank, index = int(row["rank"]), int(row["round"])
            if not (0 <= rank < ranks and 0 <= index < 20) or (rank, index) in seen:
                raise ValueError(f"invalid rank/round pair in {directory.name}")
            seen.add((rank, index))
            if msprof and (int(row["iteration"]) != index + 5 or not math.isfinite(float(row["kernel_start_us"]))):
                raise ValueError(f"invalid msprof iteration or start time in {directory.name}")
            for field in fields:
                value = float(row[field])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"invalid {field} in {directory.name}")
                slowest[field][index] = max(slowest[field][index], value)
    if len(seen) != ranks * 20:
        raise ValueError(f"incomplete timing records in {directory.name}")
    values = {field: median(times) for field, times in slowest.items()}
    if acl_p95:
        values["acl_p95_us"] = sorted(slowest["acl_us"])[18]
        if msprof:
            values["kernel_p95_us"] = sorted(slowest["kernel_us"])[18]
    return values


def partial_msprof_report(base):
    results = base / "results"
    profile = results / "msprof-01"
    state = json.loads((profile / "scheduler.json").read_text())
    plan = json.loads((results / "plan.json").read_text())
    suites = {cid: group["suite"] for group in plan for cid in group["cases"]}
    if Counter(suites.values()) != EXPECTED:
        raise ValueError("unexpected EP64 plan")
    passed = state["passed"]
    if len(set(passed)) != len(passed) or set(passed) != set(state["case_paths"]):
        raise ValueError("msprof case paths and ledger disagree")
    baseline = {}
    for line in (results / "events.jsonl").read_text().splitlines():
        event = json.loads(line)
        if event["event"] == "case_pass" and event.get("clock_align") is True:
            baseline[event["case"]] = Path(event["path"])
    rows = []
    for cid in passed:
        suite = suites[cid]
        directory = Path(state["case_paths"][cid]).resolve(strict=True)
        if directory.name != cid or not directory.is_relative_to(profile.resolve()):
            raise ValueError(f"unexpected msprof path for {cid}")
        manifest = json.loads((directory.parent / "manifest.json").read_text())
        if (manifest["warmup"], manifest["rounds"], manifest["clock_align"]) != (5,20,True):
            raise ValueError(f"unexpected sampling parameters for {cid}")
        current = case_medians(directory, suite, msprof=True, acl_p95=True)
        original = case_medians(baseline[cid], suite, acl_p95=True)
        ranks = 8 if suite in LOCAL else 64
        rows.append(dict(case=cid, ranks=ranks, baseline_acl_us=original["acl_us"],
                         baseline_acl_p95_us=original["acl_p95_us"], **current))
    rev, binary = (base / "build.ok").read_text().split()
    return dict(passed=len(rows), total=len(suites), revision=rev, binary_sha256=binary,
                measured_rank_rounds=sum(row["ranks"]*20 for row in rows), cases=rows)


def report(base, msprof=False, acl_cases=False):
    results = base / "results"
    plan = json.loads((results / "plan.json").read_text())
    if msprof:
        results = results / "msprof-01"
    suites = {}
    for group in plan:
        for cid in group["cases"]:
            if cid in suites:
                raise ValueError(f"duplicate case in plan: {cid}")
            suites[cid] = group["suite"]
    if Counter(suites.values()) != EXPECTED:
        raise ValueError("suite inventory differs from the EP64 campaign plan")
    state = json.loads((results / "scheduler.json").read_text())
    passed = state["passed"]
    if len(passed) != len(suites) or set(passed) != set(suites):
        raise ValueError(f"campaign has {len(set(passed))} unique passes")
    events = [json.loads(line) for line in (results / "events.jsonl").read_text().splitlines() if line.strip()]
    if not msprof and not any(e["event"] == "phase_complete" and e.get("passed") == e.get("total") == len(suites) for e in events):
        raise ValueError("awaiting the full campaign completion event")
    by_case = {e["case"]: e for e in events if e["event"] == "case_pass"}
    metrics = defaultdict(lambda: defaultdict(list))
    recovered = Counter()
    case_values = {}
    comparisons = {}
    for cid, suite in suites.items():
        event = by_case.get(cid, {})
        if not msprof and event.get("clock_align") is not True:
            raise ValueError(f"clock alignment is unconfirmed for {cid}")
        directory = Path(state["case_paths"][cid] if msprof else event["path"]).resolve(strict=True)
        if msprof and not directory.is_relative_to(results.resolve()):
            raise ValueError(f"case outside the msprof run: {cid}")
        if msprof and (directory.name != cid or json.loads((directory.parent / "manifest.json").read_text())["clock_align"] is not True):
            raise ValueError(f"unexpected case or clock configuration for {cid}")
        values = case_medians(directory, suite, msprof, acl_p95=acl_cases)
        if acl_cases:
            comparisons[cid] = [round(values["acl_us"], 6), round(values.pop("acl_p95_us"), 6)]
            continue
        if msprof:
            case_values[cid] = values["kernel_us"]
        for field, value in values.items():
            metrics[suite][field].append((value, cid))
        if (directory / "recovery.json").is_file():
            recovered[suite] += 1
    if acl_cases:
        ordered = sorted(suites)
        key_hash = hashlib.sha256("\n".join(ordered).encode("utf-8")).hexdigest()
        revision, binary = (base / "build.ok").read_text().split()
        return {"revision": revision, "binary_sha256": binary, "passed": len(ordered),
                "order": "sorted UTF-8 case IDs, LF joined, no trailing LF", "case_id_sha256": key_hash,
                "columns": ["acl_median_us", "acl_p95_us"],
                "rows": [comparisons[cid] for cid in ordered]}
    rows = {}
    for suite, total in EXPECTED.items():
        rows[suite] = {"passed": total, "from_checkpoint": recovered[suite]}
        for field, values in metrics[suite].items():
            ordered = sorted(values)
            rows[suite][field] = {"min": ordered[0][0], "fastest_case": ordered[0][1],
                                  "median": median(v for v, _ in ordered), "max": ordered[-1][0],
                                  "slowest_case": ordered[-1][1]}
    revision, sha256 = (base / "build.ok").read_text().split()
    if msprof:
        detail = results / "msprof-cases.csv"
        with detail.with_suffix(".tmp").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["suite", "case_id", "kernel_us"])
            writer.writerows((suites[cid], cid, case_values[cid]) for cid in suites)
        detail.with_suffix(".tmp").replace(detail)
    return {"passed": len(suites), "complete": True, "revision": revision, "binary_sha256": sha256,
            "measured_rank_rounds": sum((8 if s in LOCAL else 64) * 20 * n for s, n in EXPECTED.items()),
            "suites": rows, "results": str(results)}


def main():
    from build import SESSION
    from connection import connect, execute
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    endpoint = json.loads(binding.read_text(encoding="utf-8"))
    args = (json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
            if "--args-file" in sys.argv else {})
    base = json.loads((SESSION / "build.json").read_text())["base"]
    with connect(endpoint) as jump:
        options = ["--msprof-partial"] if args.get("msprof_partial") else ["--acl-cases"] if args.get("acl_cases") else []
        rows = execute(jump, endpoint["nodes"][0], ["python3", "-B", "-", "--report", base, *options],
                       data=Path(__file__).read_bytes(), timeout=420)
    if len(rows) != 1:
        raise RuntimeError("missing campaign report")
    print(rows[0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--report"]:
        try:
            base = Path(sys.argv[2])
            data = partial_msprof_report(base) if "--msprof-partial" in sys.argv[3:] else report(base, acl_cases="--acl-cases" in sys.argv[3:])
            print("T7 " + json.dumps(data, separators=(",", ":")))
        except (KeyError, OSError, ValueError) as error:
            print("T7 " + str(error)[:400])
            raise SystemExit(1)
    else:
        main()
