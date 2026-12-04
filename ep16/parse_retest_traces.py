"""Convert the downloaded EP16 records to Perfetto JSON on the green workstation."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

ROOT = Path(r"D:\00_项目\02_moonep_URAM\test1204 16p测试")
READER = Path.cwd() / "ep16-deploy-c2f5bbe4e6/source/tools/profiling/python"
RECORD_NAME = re.compile(r"capture\.rank(\d+)\.round(\d+)\.records")
RUNS = {
    "4d23834": ("ep16-results-1e92356a40",),
    "a0e240c": ("ep16-recovery-b0b974467f", "ep16-results-ed3c349aae"),
}
MAX_RANKS = 16


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def decode_rank(path, expected_rank):
    from tilexr_profiling.budgets import InputBudget, InputLimits
    from tilexr_profiling.records import load_record_files

    budget = InputBudget(InputLimits(max_streams=64, max_records=64 * 65536,
                                    max_memory_bytes=4 * 1024**3))
    capture, = load_record_files([path], budget=budget)
    if not capture.streams or any(stream.id >> 16 != expected_rank for stream in capture.streams):
        raise ValueError("stream rank does not match its filename")
    return capture.streams


def timing_trace(entries, case, cycles_per_us):
    events = []
    dropped = 0
    incomplete_streams = 0
    for rank, path in sorted(entries.items()):
        streams = decode_rank(path, rank)
        if len(streams) != case["launch_blocks"]:
            incomplete_streams += 1
        origin = min((record.timestamp for stream in streams for record in stream.records), default=0)
        events.append({"name": "process_name", "ph": "M", "pid": rank, "args": {"name": f"Rank {rank}"}})
        for stream in streams:
            aiv = stream.id & 0xFFFF
            dropped += stream.dropped_count
            events.append({"name": "thread_name", "ph": "M", "pid": rank, "tid": aiv,
                           "args": {"name": f"AIV {aiv}"}})
            records = stream.records
            if (stream.complete and not stream.overflow and not stream.dropped_count
                    and [record.event_id for record in records] == [1, 2]
                    and records[0].timestamp < records[1].timestamp):
                begin, end = records
                events.append({
                    "name": "Combine HT main kernel", "cat": "DirectWriter", "ph": "X", "pid": rank, "tid": aiv,
                    "ts": (begin.timestamp - origin) / cycles_per_us,
                    "dur": (end.timestamp - begin.timestamp) / cycles_per_us,
                    "args": {"begin_event_id": 1, "end_event_id": 2,
                             "begin_cycle": begin.timestamp, "end_cycle": end.timestamp},
                })
            else:
                incomplete_streams += 1
                for record in records:
                    events.append({
                        "name": f"Event {record.event_id}", "cat": "DirectWriter", "ph": "i", "s": "t",
                        "pid": rank, "tid": aiv, "ts": (record.timestamp - origin) / cycles_per_us,
                        "args": {"event_id": record.event_id, "cycle": record.timestamp},
                    })
    return events, dropped, incomplete_streams


def verify_detailed(path, entries):
    raw_counts = Counter()
    for rank, record_path in entries.items():
        streams = decode_rank(record_path, rank)
        if any(stream.dropped_count or stream.overflow or not stream.complete for stream in streams):
            raise ValueError("incomplete detailed recording")
        raw_counts[rank] = sum(len(stream.records) for stream in streams)
    trace_counts = Counter()
    with path.open(encoding="utf-8") as stream:
        if not stream.readline().strip().endswith('"traceEvents":['):
            raise ValueError("unexpected detailed trace header")
        for line in stream:
            line = line.strip()
            if line == "]}":
                break
            if line:
                event = json.loads(line.removesuffix(","))
                if event.get("ph") == "i" and "event_id" in event.get("args", {}):
                    trace_counts[event["pid"]] += 1
        else:
            raise ValueError("incomplete detailed trace JSON")
        if stream.read().strip():
            raise ValueError("trailing data after detailed trace")
    if trace_counts != raw_counts:
        raise ValueError("detailed trace event counts differ from source records")
    return sum(raw_counts.values())


def collect(run):
    groups = defaultdict(dict)
    for path in run.rglob("*.records"):
        name = RECORD_NAME.fullmatch(path.name)
        if name is None:
            raise ValueError(f"unexpected record filename: {path.name}")
        rank, round_id = map(int, name.groups())
        directory = path.parents[1]
        if path.parent.name != f"rank-{rank}" or not 0 <= rank < MAX_RANKS:
            raise ValueError("invalid rank path")
        if directory.name not in {"performance", "profile_typical"}:
            raise ValueError("unknown capture directory")
        group = groups[(directory, round_id)]
        if rank in group:
            raise ValueError("duplicate record for the same rank and round")
        group[rank] = path
    return groups


def process_run(root, run):
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in manifest["cases"]}
    cycles_per_us = manifest["cycles_per_us"]
    if manifest["shape"]["world"] != MAX_RANKS or not cycles_per_us > 0:
        raise ValueError("unexpected world size or device clock")
    groups = collect(run)
    results = []
    for (directory, round_id), entries in sorted(groups.items()):
        case_id = directory.parent.name
        case = cases[case_id]
        metadata = {
            "revision": manifest["commit"], "case": case_id, "round": round_id,
            "cycles_per_us": cycles_per_us, "clock_origin": "first_record_per_rank",
            "source_records": len(entries), "present_ranks": sorted(entries),
            "missing_ranks": sorted(set(range(MAX_RANKS)) - entries.keys()),
            "capture": directory.name, "measurement_passed": (directory.parent / "summary.json").is_file(),
        }
        if directory.name == "profile_typical":
            path = directory / f"{case_id}.perfetto.json"
            if round_id != 0 or metadata["missing_ranks"]:
                raise ValueError("unexpected detailed capture layout")
            metadata["verified_raw_events"] = verify_detailed(path, entries)
        else:
            path = directory / "traces" / f"round-{round_id:02d}.perfetto.json"
            events, dropped, incomplete_streams = timing_trace(entries, case, cycles_per_us)
            metadata.update(dropped_records=dropped, incomplete_streams=incomplete_streams)
            write_json(path, {"displayTimeUnit": "ns", "traceEvents": events, "otherData": metadata})
        results.append({**metadata, "path": str(path.relative_to(root))})
    if not groups or sum(row["source_records"] for row in results) != sum(map(len, groups.values())):
        raise ValueError("trace index does not cover all records")
    return results


def main():
    if not (READER / "tilexr_profiling/records.py").is_file():
        print(json.dumps({"error": "profiling_reader_unavailable"}), file=sys.stderr)
        return 1
    sys.path.insert(0, str(READER))
    root = Path("\\\\?\\" + str(ROOT))
    results = []
    for revision, runs in RUNS.items():
        for run in runs:
            try:
                results.extend(process_run(root, root / revision / run))
            except (KeyError, OSError, ValueError) as error:
                print(json.dumps({"run": run, "error": type(error).__name__, "detail": str(error)[:320]}),
                      file=sys.stderr)
                return 1
    index = root / "trace-index.json"
    write_json(index, {"traces": results})
    print(json.dumps({
        "root": str(ROOT), "index": index.name, "records": sum(row["source_records"] for row in results),
        "new_timing_traces": sum(row["capture"] == "performance" for row in results),
        "verified_detailed_traces": sum(row["capture"] == "profile_typical" for row in results),
        "timing_traces_with_missing_ranks": sum(bool(row["missing_ranks"]) for row in results),
        "timing_traces_from_incomplete_sweep_case": sum(not row["measurement_passed"] for row in results),
        "trace_subdirectory": "performance/traces",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
