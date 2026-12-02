"""Measure per-rank gaps between the last EP16 forward and receive drains."""
import argparse
import json
from pathlib import Path
import shlex

import benchmark

READ = r'''
import json
from pathlib import Path
import statistics
import struct
import sys

root = Path(sys.argv[1])
revision = sys.argv[2]
assert (root / "build-revision").read_text().strip() == revision
workers = dict(relay=range(16, 40), receiver=range(40, 56))
event_ids = dict(relay=1547, receiver=1545)


def stats(values):
    return [round(value, 3) for value in
            (statistics.mean(values), statistics.quantiles(values, n=100, method="inclusive")[94], max(values))]


def inspect(directory, bs):
    summary = json.loads((directory / "summary.json").read_text())
    assert summary["passed"] and summary["stage_details_enabled"] and summary["profile_mode"] == "full"
    assert (summary["ep_size"], summary["bs"], summary["warmup"], summary["measured"]) == (16, bs, 10, 50)
    per_rank, all_gaps = [], []
    ends = {role: [] for role in workers}
    peak = None
    event_count = 0
    for rank in range(16):
        path = directory / f"rank{rank}"
        raw = memoryview((path / "events.bin").read_bytes())
        rows = (path / "rounds.jsonl").read_text().splitlines()
        assert len(rows) == 60 and len(raw) % 16 == 0
        event_count += len(raw) // 16
        gaps = []
        for index in range(10, 60):
            row = json.loads(rows[index])
            assert (row["rank"], row["round"], row["bs"], row["profile_mode"], row["verified"]) == (
                rank, index, bs, "full", True)
            assert len(row["cores"]) == len(row["event_ranges"]) == 56
            origin = min(start for start, _ in row["cores"])
            latest = {}
            for role, core_ids in workers.items():
                times = []
                for core in core_ids:
                    offset, count = row["event_ranges"][core]
                    assert offset % 16 == 0 and count > 0 and 0 <= offset < offset + count * 16 <= len(raw)
                    markers = [(event & 65535, stamp) for event, stamp in
                               struct.iter_unpack("<QQ", raw[offset:offset + count * 16])
                               if event & 65535 in (event_ids[role], 1000)]
                    (end_event, end_time), (sync_event, sync_time) = markers
                    start, end = row["cores"][core]
                    assert (end_event, sync_event) == (event_ids[role], 1000)
                    assert start <= end_time <= sync_time <= end
                    times.append((end_time, core))
                latest[role] = max(times)
                ends[role].append((latest[role][0] - origin) / 1000)
            forward, receiver = latest["relay"], latest["receiver"]
            gap = (receiver[0] - forward[0]) / 1000
            gaps.append(gap)
            if peak is None or gap > peak[0]:
                peak = (gap, rank, index, forward[1], receiver[1])
        per_rank.append(stats(gaps))
        all_gaps.extend(gaps)
    assert event_count == summary["event_count"] and len(all_gaps) == 800
    return dict(rank=per_rank, all=stats(all_gaps), min=round(min(all_gaps), 3),
                nonpositive=sum(value <= 0 for value in all_gaps),
                end_mean=[round(statistics.mean(ends[role]), 3) for role in workers],
                peak=[round(peak[0], 3), *peak[1:]])


runs = {
    "77b763748a4fd4b07db0ba2d9341c2fe2623637c": (
        (32, "bs32-full-retry1"), (64, "bs64-full-retry1"), (128, "bs128-full-retry2")),
    "98bdc4318abb15c655f9da5100dba9bece1b70a6": ((256, "bs256-full"),),
}
cases = {bs: inspect(root / directory, bs) for bs, directory in runs[revision]}
print(json.dumps(dict(revision=revision, warmup=10, measured=50, columns=["mean", "p95", "max"],
                      cases=cases), separators=(",", ":")))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    revision = args["revision"]
    assert revision in {
        "77b763748a4fd4b07db0ba2d9341c2fe2623637c",
        "98bdc4318abb15c655f9da5100dba9bece1b70a6",
    }
    command = shlex.join(["python3", "-", f"/root/ubx-ep16-full-{revision[:7]}", revision])
    result = benchmark.ssh("90.90.93.188", command, payload=READ.encode(), timeout=95,
                           stage="EP16 forward and receive drain analysis")
    print(json.dumps(json.loads(result), separators=(",", ":")))


if __name__ == "__main__":
    main()
