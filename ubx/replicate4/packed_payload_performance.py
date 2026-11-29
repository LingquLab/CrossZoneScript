"""Benchmark two pinned EP32 revisions and keep the selected traces in green."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import shlex
import time

import benchmark
import retest_two_groups
from rdma_send_comparison import sender_stats
from sender_planning_bench import case_path

HOSTS = ("90.90.93.83", "90.90.93.86")
BASE = "f8ef0e5fa7850c74fa206a7a3e531d1451743a0c"
PACKED = "5ae0602fc1fc5ba87c266b535d5a5e4758f6cb89"

RELAY_TIMINGS = """
import json
from pathlib import Path
import struct
import sys

root, first_rank = Path(sys.argv[1]), int(sys.argv[2])
receipt = json.loads((root / 'host-result.json').read_text())
assert receipt['passed'] and receipt['route_distribution'] == 'replicate16'
per_round = [[] for _ in range(50)]
loads, total, blocks, token_copies = 0, 0, 0, 0
for rank in range(first_rank, first_rank + 16):
    directory = root / f'rank{rank}'
    queues = json.loads((directory / 'rdma-queues.json').read_text())
    blocks += sum(q['producer'] for q in queues)
    token_copies += sum(q['payload_tokens'] for q in queues)
    rows = (directory / 'rounds.jsonl').read_text().splitlines()
    assert len(rows) == 60
    with (directory / 'events.bin').open('rb') as events:
        for i, line in enumerate(rows[10:]):
            row = json.loads(line)
            assert row['tick_hz'] == 1000000000 and row['round'] == 10 + i
            for core in row['cores'][24:40]:
                events.seek(core['event_offset'])
                data = events.read(16 * core['profile']['count'])
                starts = {}
                ticks = 0
                for packed, stamp in struct.iter_unpack('<QQ', data):
                    event, token = packed & 65535, (packed >> 16) & 65535
                    if event == 62:
                        starts[token] = stamp
                    elif event == 63 and token in starts:
                        end = starts.pop(token)
                        assert stamp >= end
                        ticks += stamp - end
                        loads += 1
                if ticks:
                    per_round[i].append(ticks)
                    total += ticks
assert loads and token_copies % 60 == blocks % 60 == 0
print(json.dumps(dict(loads=loads, ticks=total, tokens=token_copies//60,
                      blocks=blocks//60, maxima=[max(r, default=0) for r in per_round])))
"""


def readiness(pool):
    source = Path(__file__).with_name("run_remote.py").read_text().split('if __name__ == "__main__":', 1)[0]
    source += """
if __name__ == '__main__':
    with ThreadPoolExecutor(max_workers=8) as pool:
        observed = list(pool.map(device_occupants, range(16)))
    print(json.dumps([i for i, pids in enumerate(observed) if pids]))
"""
    deadline = time.monotonic() + 120
    while True:
        busy = list(pool.map(lambda host: json.loads(benchmark.ssh(
            host, "python3 -", payload=source.encode(), stage="NPU occupancy")), HOSTS))
        if not any(busy):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"NPU occupancy on {HOSTS}: {busy}")
        time.sleep(5)


def relay_stats(pool, revision, run):
    root = f"/root/ubx-replicate4-rdma-two-groups-bs32-{revision[:7]}/{run}"
    def read(index):
        command = shlex.join(["python3", "-", root, str(16 * index)])
        return json.loads(benchmark.ssh(
            HOSTS[index], command, payload=RELAY_TIMINGS.encode(), timeout=180, stage="relay timing"))
    halves = list(pool.map(read, range(2)))
    return dict(
        tokens=[part["tokens"] for part in halves],
        sq_blocks=[part["blocks"] for part in halves],
        loads=sum(part["loads"] for part in halves),
        mean_load_issue_us=sum(part["ticks"] for part in halves) /
        (1000 * sum(part["loads"] for part in halves)),
        round_max_load_issue_us=benchmark.timings(
            [max(left, right) / 1000 for left, right in zip(*(part["maxima"] for part in halves))]),
    )


def measure(pool, args, revision, bs, ports):
    run = f"full-bs{bs}-f50-{args['run_tag']}"
    result = retest_two_groups.main(dict(
        bs=bs, hosts=HOSTS, gid_indexes={HOSTS[0]: 2, HOSTS[1]: 1},
        revision=revision, ports=ports, idle_wait=120, run_name=run,
        route_mode="replicate16", route_blocks_per_round=1,
        destination=args["destination"], verify_trace_identity=False,
        output_layout="receiver_global_expert_order_v1",
    ))
    assert result["passed"] and result["route_qps_verified"] == 512
    sender = sender_stats(pool, revision, bs, result["route_sha256"], run)
    relay = relay_stats(pool, revision, run)
    assert relay["tokens"] == sender["tokens_per_host"]
    return dict(dispatch=result, sender=sender, relay=relay)


def compact(report):
    dispatch, sender, relay = (report[name] for name in ("dispatch", "sender", "relay"))
    return dict(
        core_mean=round(dispatch["core_mean_us"], 3),
        rank_mean=round(sender["rank_span"]["all"]["mean_us"], 3),
        round_rank_max_mean=round(sender["rank_span"]["round_max"]["mean_us"], 3),
        round_rank_max_p95=round(sender["rank_span"]["round_max"]["p95_us"], 3),
        submit_mean=round(sender["submit"]["all"]["mean_us"], 3),
        doorbell_to_cq_mean=round(sender["doorbell_to_cq"]["all"]["mean_us"], 3),
        cq_wait_mean=round(sender["cq_wait"]["all"]["mean_us"], 3),
        relay_load_issue_mean=round(relay["mean_load_issue_us"], 3),
        relay_round_max_load_issue_mean=round(relay["round_max_load_issue_us"]["mean_us"], 3),
        sq_blocks=sum(relay["sq_blocks"]),
        traces=dispatch["trace_count"],
    )


def main(args):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    assert tuple(args["batch_sizes"]) in ((32,), (64,), (128,), (32, 64, 128), (64, 128))
    rows = []
    with ThreadPoolExecutor(2) as pool:
        readiness(pool)
        for bs in args["batch_sizes"]:
            base = measure(pool, args, BASE, bs, [28000, 31000, 34000])
            candidate = measure(pool, args, PACKED, bs, [29500, 32500, 35500])
            for field in ("hosts", "rdma_gid_indexes", "route_sha256", "runtime_revision"):
                assert base["dispatch"][field] == candidate["dispatch"][field], field
            assert base["relay"]["tokens"] == candidate["relay"]["tokens"]
            detail = dict(bs=bs, baseline=base, candidate=candidate)
            report = case_path(destination, bs, PACKED) / "packed-payload-performance.json"
            report.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            rows.append(dict(bs=bs, tokens=sum(base["relay"]["tokens"]),
                             baseline=compact(base), candidate=compact(candidate)))
    print(json.dumps(dict(hosts=HOSTS, baseline=BASE, candidate=PACKED,
                          green_results=str(destination), cases=rows), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
