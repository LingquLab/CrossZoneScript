"""Run one clock-aligned EP32 BS32 benchmark and summarize sender stages."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex

import benchmark
import profile_modes_benchmark


READ = r"""
import json
from pathlib import Path
import struct
import sys

root, rev, first = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
receipt = json.loads((root / "host-result.json").read_text())
assert receipt["revision"] == rev and receipt["passed"] and receipt["clock_aligned"]
assert receipt["profile_mode"] == "full" and receipt["measured"] == 50 and len(receipt["ranks"]) == 16
stages = ((12,13), (32,33), (34,35), (109,39), (38,39))
values = [[] for stage in stages]
wqes = tokens = payload_bytes = 0
for rank in range(first, first + 16):
    folder = root / f"rank{rank}"
    rows = (folder / "rounds.jsonl").read_text().splitlines()
    queues = json.loads((folder / "rdma-queues.json").read_text())
    assert len(rows) == 60 and len(queues) == 16
    for q in queues:
        assert q["producer"] == q["completed"] == q["payload_wqes"]
        wqes += q["payload_wqes"]
        tokens += q["payload_tokens"]
        payload_bytes += q["payload_bytes"]
    with (folder / "events.bin").open("rb") as raw:
        for round_id, line in enumerate(rows[10:], 10):
            row = json.loads(line)
            assert (row["revision"], row["bs"], row["rank"], row["round"]) == (rev, 32, rank, round_id)
            assert row["verified"] and row["clock_aligned"] and row["tick_hz"] == 10**9
            for core in row["cores"][:16]:
                profile = core["profile"]
                assert not profile["dropped"]
                raw.seek(core["event_offset"])
                events = {}
                for event, tick in struct.iter_unpack("<QQ", raw.read(profile["count"] * 16)):
                    events.setdefault(event & 65535, tick)
                if 109 not in events:
                    continue
                for series, (begin, end) in zip(values, stages):
                    assert events[end] >= events[begin]
                    series.append(events[end] - events[begin])
assert wqes % 60 == tokens % 60 == payload_bytes % 60 == 0
print(json.dumps([values, [wqes//60, tokens//60, payload_bytes//60]], separators=(",", ":")))
"""


def main(args):
    profile_modes_benchmark.main(dict(args, batch_sizes=[32], modes_by_batch={"32": ["full"]}))
    revision = args["revision"]
    remote = (f"/root/ubx-replicate4-rdma-two-groups-bs32-{revision[:7]}"
              f"/full-bs32-f50-{args['run_suffix']}-full")

    def read(index):
        cmd = shlex.join(["python3", "-", remote, revision, str(index * 16)])
        return json.loads(benchmark.ssh(args["hosts"][index], cmd, payload=READ.encode(),
                                        timeout=120, stage="BS32 UB-copy sender stages"))

    with ThreadPoolExecutor(2) as pool:
        (left, left_counts), (right, right_counts) = pool.map(read, range(2))
    names = ("planning", "payload_staging", "wqe_submit", "doorbell_to_cq", "cq_wait")
    timings = {}
    for name, a, b in zip(names, left, right):
        stats = benchmark.timings([tick / 1000 for tick in a + b])
        timings[name] = [stats["samples"], round(stats["mean_us"], 3), round(stats["p95_us"], 3)]
    result = dict(revision=revision, bs=32, timing_columns=["samples", "mean_us", "p95_us"],
                  stages=timings, wqes_tokens_bytes_per_host=[left_counts, right_counts])
    destination = Path(args["destination"])
    (destination / "sender-stages-bs32.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
