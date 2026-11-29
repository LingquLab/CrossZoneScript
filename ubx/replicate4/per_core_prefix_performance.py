"""Run pinned EP32 dispatch and report when the peer prefix starts and completes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import retest_two_groups

HOSTS = ("90.90.93.83", "90.90.93.86")
COUNTERS = r"""
import json
from pathlib import Path
import struct
import sys

run = Path(sys.argv[1])
revision, first = sys.argv[2], int(sys.argv[3])
receipt = json.loads((run / "host-result.json").read_text())
assert receipt["revision"] == revision and receipt["passed"] and receipt["clock_aligned"]
metrics = {name: [] for name in ("rank_time", "local_start", "local_prefix", "peer_start", "peer_prefix")}
for rank in range(first, first + 16):
    folder = run / f"rank{rank}"
    rows = (folder / "rounds.jsonl").read_text().splitlines()
    assert len(rows) == 60
    with (folder / "events.bin").open("rb") as stream:
        for index, line in enumerate(rows[10:], 10):
            row = json.loads(line)
            assert (row["rank"], row["round"], row["tick_hz"], row["receiver_schedule"]) == (
                rank, index, 1000000000, "dense_per_core_prefix_v1")
            cores = row["cores"]
            assert [core["core"] for core in cores] == list(range(56))
            metrics["rank_time"].append(max(c["profile"]["end"] for c in cores) -
                                        min(c["profile"]["start"] for c in cores))
            for core in cores[:16] + cores[40:]:
                profile = core["profile"]
                stream.seek(core["event_offset"])
                events = stream.read(16 * profile["count"])
                marks = [(packed & 0xffff, tick) for packed, tick in struct.iter_unpack("<QQ", events)
                         if packed & 0xffff in (1550, 1551)]
                assert [tag for tag, _ in marks] == [1550, 1551]
                start, end = marks[0][1], marks[1][1]
                assert profile["start"] <= start <= end <= profile["end"]
                role = "local" if core["core"] < 16 else "peer"
                metrics[role + "_start"].append(start - profile["start"])
                metrics[role + "_prefix"].append(end - start)
print(json.dumps(metrics, separators=(",", ":")))
"""


def collect(pool, summary, revision):
    def read(index):
        command = shlex.join(["python3", "-", str(benchmark.OUTPUT), revision, str(16 * index)])
        data = benchmark.ssh(HOSTS[index], command, payload=COUNTERS.encode(),
                             timeout=180, stage="peer prefix timing")
        return json.loads(data)

    halves = list(pool.map(read, range(2)))
    metrics = {key: benchmark.timings([ticks / 1000 for part in halves for ticks in part[key]])
               for key in halves[0]}
    folder = Path(summary["local_results"])
    readiness = {"local": [], "peer": []}
    for rank in range(32):
        trace = json.loads((folder / f"rank{rank}/dispatch.last.trace.json").read_bytes())
        points = [event for event in trace["traceEvents"] if event["name"] == "route_all_peers_ready"]
        assert {event["tid"] for event in points} == set(range(16)) | set(range(40, 56))
        for event in points:
            role = "local" if event["tid"] < 16 else "peer"
            readiness[role].append(event["args"]["core_entry_us"])
    for role, samples in readiness.items():
        metrics[role + "_routes_ready_last_round"] = benchmark.timings(samples)
    (folder / "per-core-prefix-performance.json").write_text(
        json.dumps(dict(dispatch=summary, timing=metrics), indent=2) + "\n", encoding="utf-8")
    return metrics


def main(args):
    revision = args["revision"]
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    rows = {}
    with ThreadPoolExecutor(2) as pool:
        for bs in args["batch_sizes"]:
            directory = destination / f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86"
            saved = directory / "summary.json"
            summary = retest_two_groups.main(dict(
                bs=bs, hosts=HOSTS, gid_indexes={HOSTS[0]: 2, HOSTS[1]: 1},
                revision=revision, ports=[28000 + 10 * bs, 32500, 35000], idle_wait=180,
                run_name=f"full-bs{bs}-f50-per-core-prefix",
                route_mode="replicate4", route_blocks_per_round=1,
                destination=str(destination), verify_trace_identity=False,
                output_layout="receiver_global_expert_order_v1",
                mode=args.get("mode", "initial"), saved_summary=saved if saved.is_file() else None,
            ))
            assert summary["passed"] and summary["route_qps_verified"] == 128
            stats = collect(pool, summary, revision)
            rows[bs] = [round(summary["core_mean_us"], 3), round(stats["rank_time"]["mean_us"], 3),
                        [[round(stats[role + suffix][key], 3) for key in ("mean_us", "p95_us")]
                         for role in ("local", "peer")
                         for suffix in ("_routes_ready_last_round", "_start", "_prefix")],
                        summary["trace_count"]]
    print(json.dumps(dict(revision=revision, cases=rows, path=str(destination)), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
