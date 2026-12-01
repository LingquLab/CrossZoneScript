"""Summarize paired sender timings from the on-device system-cycle counter (1 GHz)."""
from collections import defaultdict
import csv
import json
import math
import statistics
import sys


def summary(values):
    ordered = sorted(values)
    return [round(statistics.mean(ordered) / 1000, 3),
            round(ordered[math.ceil(0.95 * len(ordered)) - 1] / 1000, 3)]


def main(path, device):
    launches = [defaultdict(list), defaultdict(list)]
    series = [{}, {}]
    keys = set()
    with open(path, newline="") as source:
        for row in csv.reader(source):
            round_id, rank, variant, core, start, pl0, pl1, prep0, prep1, sub, db, status = map(int, row)
            key = round_id, rank, core
            assert variant in (0, 1) and (variant, *key) not in keys and status == 0
            keys.add((variant, *key))
            if db:
                assert 0 < start <= pl0 <= pl1 <= prep0 <= prep1 <= sub <= db
                series[variant][key] = (db-start, pl1-pl0, prep1-prep0, db-sub)
                launches[variant][key[:2]].append(db-start)
            else:
                assert 0 < start <= pl0 <= pl1 and not (prep0 or prep1 or sub)
    assert len(keys) == 50 * 32 * 16 * 2
    assert series[0] and series[0].keys() == series[1].keys()
    assert len(launches[0]) == 50 * 32 and launches[0].keys() == launches[1].keys()
    stages = ("entry_to_doorbell", "planning", "prepare", "submit_to_doorbell")
    metrics = {}
    for index, stage in enumerate(stages):
        base = [value[index] for value in series[0].values()]
        copy = [series[1][key][index] for key in series[0]]
        metrics[stage] = [summary(base), summary(copy), round(statistics.mean(b-a for a, b in zip(base, copy))/1000, 3)]
    last_base = [max(values) for values in launches[0].values()]
    last_copy = [max(launches[1][key]) for key in launches[0]]
    metrics["per_launch_max_core_duration"] = [summary(last_base), summary(last_copy),
        round(statistics.mean(b-a for a, b in zip(last_base, last_copy))/1000, 3)]
    print(json.dumps(dict(bs=32, npu=int(device), logical_ranks=32, sender_cores=16,
        warmup=10, measured=50, doorbell_samples=len(series[0]), p95_method="nearest_rank",
        metrics_us=metrics), separators=(",", ":")))


if __name__ == "__main__":
    main(*sys.argv[1:])
