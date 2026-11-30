"""Measure compact EP32 route sends and retain the selected traces in green."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import retest_two_groups

REVISION = "8d22660c1e216a343ccab76f7b38221c47e6302a"
HOSTS = ("90.90.93.83", "90.90.93.86")

READ_METRICS = r"""
import json
from pathlib import Path
import struct
import sys

output = Path(sys.argv[1])
revision, first, bs = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
receipt = json.loads((output / "host-result.json").read_text())
assert (receipt["revision"], receipt["warmup"], receipt["measured"]) == (revision, 10, 50)
assert receipt["passed"] and receipt["clock_aligned"] and receipt["route_distribution"] == "replicate4"
metrics = {name: [[] for _ in range(50)] for name in (
    "rank_span", "route_send", "entry_to_doorbell", "relay_wait", "receiver_wait", "receiver_load"
)}
pairs = {1506: 1507, 1516: 1517, 1518: 1519}
for rank in range(first, first + 16):
    directory = output / f"rank{rank}"
    rounds = (directory / "rounds.jsonl").read_text().splitlines()
    assert len(rounds) == 60
    with (directory / "events.bin").open("rb") as raw:
        for index, line in enumerate(rounds[10:]):
            row = json.loads(line)
            assert (row["rank"], row["round"], row["bs"], row["tick_hz"]) == (
                rank, index + 10, bs, 1000000000
            )
            assert row["verified"] and row["route_input_bytes"] == bs * 16
            cores = row["cores"]
            assert [core["core"] for core in cores] == list(range(56))
            metrics["rank_span"][index].append(
                max(core["profile"]["end"] for core in cores) -
                min(core["profile"]["start"] for core in cores)
            )
            if not row["route_sync_detail_enabled"]:
                continue
            for core in cores[24:]:
                lane = core["core"]
                profile = core["profile"]
                raw.seek(core["event_offset"])
                data = raw.read(16 * profile["count"])
                assert len(data) == 16 * profile["count"]
                starts = {}
                spans = {event: [] for event in pairs.values()}
                for packed, stamp in struct.iter_unpack("<QQ", data):
                    event = packed & 0xffff
                    if event in pairs:
                        starts[pairs[event]] = stamp
                    elif event in spans:
                        start = starts.pop(event)
                        assert stamp >= start
                        spans[event].append((stamp - start, stamp))
                assert not starts
                if lane < 28:
                    (elapsed, end), = spans[1519]
                    metrics["route_send"][index].append(elapsed)
                    metrics["entry_to_doorbell"][index].append(end - profile["start"])
                if lane < 40:
                    assert len(spans[1507]) == 2
                    metrics["relay_wait"][index].extend(duration for duration, _ in spans[1507])
                else:
                    (wait, _), = spans[1507]
                    (load, _), = spans[1517]
                    metrics["receiver_wait"][index].append(wait)
                    metrics["receiver_load"][index].append(load)
print(json.dumps(metrics))
"""


def route_metrics(pool, bs, summary, revision):
    def read(index):
        command = shlex.join([
            "python3", "-", str(benchmark.OUTPUT), revision, str(index * 16), str(bs),
        ])
        return json.loads(benchmark.ssh(
            HOSTS[index], command, payload=READ_METRICS.encode(), timeout=240,
            stage=f"BS{bs} compact route timing",
        ))

    halves = list(pool.map(read, range(2)))
    stats = {}
    for name in halves[0]:
        rounds = [left + right for left, right in zip(halves[0][name], halves[1][name])
                  if left or right]
        assert len(rounds) == (50 if name == "rank_span" else 1)
        stats[name] = {"all": benchmark.timings([ticks / 1000 for values in rounds for ticks in values])}
        if name == "rank_span":
            stats[name]["round_max"] = benchmark.timings([max(values) / 1000 for values in rounds])
    report = dict(summary, route_bytes_per_copy=bs * 16 + 32, route_timing=stats)
    path = Path(summary["local_results"]) / "compact-route-performance.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return stats


def mean_p95(stats):
    return [round(stats[key], 3) for key in ("mean_us", "p95_us")]


def main(args):
    revision = args.get("revision", REVISION)
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    sizes = tuple(args["batch_sizes"])
    assert sizes and len(set(sizes)) == len(sizes) and set(sizes) <= {32, 64, 128}
    ports = {32: [28900, 31000, 34000], 64: [30000, 32000, 35000],
             128: [31100, 33000, 36000]}
    rows = []
    extra_ports = args.get("extra_ports", [])
    gid_indexes = args.get("gid_indexes", {HOSTS[0]: 2, HOSTS[1]: 1})
    run_tag = args.get("run_tag", "compact-route")
    retest_two_groups.TOOLKIT = args.get("toolkit", retest_two_groups.TOOLKIT)
    with ThreadPoolExecutor(2) as pool:
        for bs in sizes:
            local_case = destination / f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86"
            saved = local_case / "summary.json"
            mode = "collect" if saved.is_file() else args.get("mode", "initial")
            summary = retest_two_groups.main(dict(
                bs=bs, hosts=HOSTS, gid_indexes=gid_indexes,
                revision=revision, ports=ports[bs] + extra_ports, idle_wait=120,
                build_tag=args.get("build_tag", ""),
                run_name=f"full-bs{bs}-f50-{run_tag}",
                route_mode="replicate4", route_blocks_per_round=1,
                destination=str(destination), verify_trace_identity=False,
                output_layout="receiver_global_expert_order_v1",
                mode=mode, saved_summary=saved if saved.is_file() else None,
            ))
            assert summary["passed"] and summary["route_qps_verified"] == 128
            stats = route_metrics(pool, bs, summary, revision)
            rows.append(dict(
                bs=bs, bytes_per_route=bs * 16 + 32, ranks=summary["verified_ranks"],
                core_mean=round(summary["core_mean_us"], 3),
                rank_mean=round(stats["rank_span"]["all"]["mean_us"], 3),
                round_rank_max=mean_p95(stats["rank_span"]["round_max"]),
                route_send=mean_p95(stats["route_send"]["all"]),
                entry_to_doorbell=mean_p95(stats["entry_to_doorbell"]["all"]),
                relay_wait=mean_p95(stats["relay_wait"]["all"]),
                receiver_wait=mean_p95(stats["receiver_wait"]["all"]),
                receiver_load=mean_p95(stats["receiver_load"]["all"]),
                traces=summary["trace_count"], slowest=summary["slowest"],
            ))
    print(json.dumps(dict(revision=revision, hosts=HOSTS, clock_aligned=True,
                          warmup=10, measured=50, route_timing_round=59,
                          timing_columns=["mean_us", "p95_us"],
                          cases=rows, green_results=str(destination)), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
