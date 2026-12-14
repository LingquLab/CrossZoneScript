"""Summarize profiler task records, never sum overlapping kernels."""
import csv
import json
import math
from pathlib import Path
import statistics
import sys


def describe(values):
    ordered = sorted(values)
    position = (len(values) - 1) * .95
    lo, hi = math.floor(position), math.ceil(position)
    mean = statistics.mean(values)
    deviation = statistics.stdev(values) if len(values) > 1 else 0
    return dict(count=len(values), mean=mean, median=statistics.median(values),
                min=min(values), max=max(values), p95=ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo),
                standard_deviation=deviation, standard_deviation_ddof=1,
                coefficient_of_variation=deviation / mean if mean else None)


def first(row, names, required=True):
    for name in names:
        if row.get(name, "").strip():
            return row[name]
    if required:
        raise ValueError(f"Missing columns {names}; fields={list(row)}")
    return None


def main():
    root = Path(sys.argv[1])
    ranks = []
    grouped = {}
    for rank in range(64):
        directory = root / f"rank{rank:04d}"
        metadata = json.loads((directory / "metadata.json").read_text())
        correctness = json.loads((directory / "correctness.json").read_text())
        assert correctness["status"] == "PASS"
        candidates = sorted(directory.rglob("kernel_details*.csv"))
        assert len(candidates) == 1, (rank, candidates)
        timeline_path = candidates[0].with_name("trace_view.json")
        timeline_data = json.loads(timeline_path.read_text())
        events = timeline_data.get("traceEvents", []) if isinstance(timeline_data, dict) else timeline_data
        observed_exp_calls = sum(event.get("ph") == "X" and event.get("name") == "aten::exp" for event in events)
        observed_allreduce_calls = sum(event.get("ph") == "X" and event.get("name") == "c10d::allreduce_" for event in events)
        assert observed_exp_calls == 20, (rank, observed_exp_calls)
        assert observed_allreduce_calls == 1, (rank, observed_allreduce_calls)
        timeline = {}
        for event in events:
            if event.get("ph") != "X" or "mega_moe_impl" not in event.get("name", ""):
                continue
            key = (event["name"], float(event["ts"]))
            assert key not in timeline, (rank, "duplicate timeline kernel", key)
            timeline[key] = event
        records = {}
        with candidates[0].open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                matches = [row.get(k, "") for k in ("Name", "Kernel Name", "KernelName", "Type", "Op Name")
                           if "mega_moe_impl" in row.get(k, "")]
                if not matches:
                    continue
                name = matches[0]
                start = float(first(row, ("Start Time(us)", "Task Start Time(us)")))
                duration = float(first(row, ("Duration(us)", "Task Duration(us)")))
                kind_source = "Task Type" if row.get("Task Type", "").strip() not in ("", "N/A") else "Accelerator Core"
                kind = row.get(kind_source, "").strip()
                if kind in ("", "N/A"):
                    event = timeline[(name, start)]
                    assert abs(duration - float(event["dur"])) <= .001, (rank, "duration mismatch", start)
                    kind = event["args"]["Task Type"]
                    assert kind not in ("", "N/A")
                    kind_source = "trace_view.json args.Task Type; joined by kernel name and start time"
                raw_wait = first(row, ("Wait Time(us)", "Task Wait Time(us)"), required=False)
                wait = float(raw_wait) if raw_wait is not None else None
                assert math.isfinite(duration) and duration >= 0
                records.setdefault((name, kind, kind_source), []).append((start, duration, wait))
        assert records, (rank, "no target kernel records")
        detail = []
        for key, rows in records.items():
            rows.sort()
            assert len(rows) == 30, (rank, key, len(rows))
            retained = rows[5:]
            durations = [r[1] for r in retained]
            waits = [r[2] for r in retained]
            detail.append(dict(kernel_name=key[0], task_type=key[1], task_type_source=key[2], submitted=30, retained=25,
                               duration_us=describe(durations),
                               wait_us=describe(waits) if all(v is not None for v in waits) else None))
            grouped.setdefault(key, {})[rank] = retained
        ranks.append(dict(rank=rank, kernel_details=detail, metadata=metadata,
                          observed_exp_calls=observed_exp_calls, observed_allreduce_calls=observed_allreduce_calls,
                          clock_alignment=json.loads((directory / "clock_alignment.json").read_text())))
    summary = []
    assert all(entry["metadata"]["world_size"] == 64 for entry in ranks)
    assert all(entry["metadata"]["extension_sha256"] == "3da9b4eecccafc7f27e93af1294d1db5f92c0a6b3ebe1f6baa336edf6b397f46" for entry in ranks)
    for rank in range(64):
        checks = json.loads((root / f"rank{rank:04d}/clock_validation.json").read_text())
        assert len(checks) == 3
        assert len(list((root / f"rank{rank:04d}").glob("native-timer-*/rank*_timer.json"))) == 3

    assert len({entry["metadata"]["extension_sha256"] for entry in ranks}) == 1
    assert len({json.dumps(entry["metadata"]["communication_library_sha256"], sort_keys=True) for entry in ranks}) == 1
    assert all(entry["metadata"]["revision"] == "8437522b3f29e1883c97861ee0c14990bb8da20a" for entry in ranks)
    for (name, kind, kind_source), by_rank in grouped.items():
        assert len(by_rank) == 64
        means = {rank: statistics.mean(r[1] for r in rows) for rank, rows in by_rank.items()}
        slowest = [max(rows[i][1] for rows in by_rank.values()) for i in range(25)]
        ranges = [max(rows[i][1] for rows in by_rank.values()) - min(rows[i][1] for rows in by_rank.values()) for i in range(25)]
        summary.append(dict(kernel_name=name, task_type=kind, task_type_source=kind_source,
                            pooled_duration_us=describe([r[1] for rows in by_rank.values() for r in rows]),
                            pooled_wait_us=describe([r[2] for rows in by_rank.values() for r in rows])
                            if all(r[2] is not None for rows in by_rank.values() for r in rows) else None,
                            rank_mean_duration_us=describe(list(means.values())),
                            slowest_rank_per_iteration_us=describe(slowest),
                            fastest_mean_rank=min(means, key=means.get), slowest_mean_rank=max(means, key=means.get),
                            per_iteration_range_max_us=max(ranges)))
    report = dict(status="PASS", ranks=64, submitted_per_rank=30, retained_per_rank=25,
                  kernel_details=summary, rank_details=ranks,
                  end_to_end_latency=None, aiv_metadata_time="see separate native-timer-00/01/02 diagnostic CSV/JSON")
    (root / "statistics.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "rank_details"}))


if __name__ == "__main__":
    main()
