"""Recover completed R25 summaries and finish the read-only R26 BS64 comparison."""
import argparse
import json
import math
from pathlib import Path

from native_saved_tail import read
from reduce_stage_pairs import FIELDS, LANES, PAIRS, inspect_trial

ORIGINAL = "ep64-r25-r26-direct-parent-reduce-tail"
ORIGINAL_SHA = "144343ff4f6beb11079e8787793580d6b9a228f5"


def number(value):
    assert type(value) in (int, float) and math.isfinite(value)
    return value


def distribution(row, limit):
    n = row["n"]
    assert type(n) is int and 0 <= n <= limit
    if n == 0:
        return {"n": 0}
    return {"n": n, "p50_us": number(row["p50_us"]), "p95_us": number(row["p95_us"])}


def rank_ids(ids):
    assert isinstance(ids, list) and 1 <= len(ids) <= 64
    assert all(type(r) is int and 0 <= r < 64 for r in ids) and len(ids) == len(set(ids))
    return sorted(ids)


def projection(report, trial):
    parent, candidate = PAIRS[trial]
    run, sha, label = candidate
    assert (report["run"], report["candidate"], report["parent"]) == (run, sha, parent[1])
    assert report["direct_pair_available"] is True
    assert report["trace_archive"] in (run + "-timers", run + "-trace-recovery")
    core = {k: distribution(report["paired_core_delta_us"][k], 2048) for k in FIELDS}
    rank = {k: distribution(report["paired_rank_finish_delta_from_first_send_us"][k], 64) for k in LANES}
    assert all(row["n"] == 64 for row in rank.values())
    latency = {tag: {p: number(report["latency_us"][tag][p]) for p in ("p50", "p95")}
               for tag in ("historical-native-mte", parent[2], label) if tag in report["latency_us"]}
    fleet = {}
    for tag in (parent[2], label):
        f = report["fleet"][tag]
        assert f["nonself_payload_bytes"] == 247726080
        lanes = f["last_reduce"]
        fleet[tag] = dict(nonself_payload_bytes=247726080,
                          first_send_to_kernel_end_us=number(f["first_send_to_kernel_end_us"]),
                          last_reduce_to_kernel_end_us=number(f["last_reduce_to_kernel_end_us"]),
                          last_reduce_ranks=rank_ids(f["last_reduce_ranks"]),
                          candidate_minus_parent_finish_at_those_ranks_us=distribution(
                              f["candidate_minus_parent_finish_at_those_ranks_us"], 64),
                          last_reduce={k: dict(ranks=rank_ids(lanes[k]["ranks"]),
                                              end_from_first_send_us=number(lanes[k]["end_from_first_send_us"]))
                                       for k in LANES})
        tail = fleet[tag]
        assert tail["candidate_minus_parent_finish_at_those_ranks_us"]["n"] == len(tail["last_reduce_ranks"])
    return dict(candidate=sha, parent=parent[1], trace_archive=report["trace_archive"],
                bs=64, latency_us=latency, paired_core_delta_us=core,
                paired_rank_finish_delta_from_first_send_us=rank, fleet=fleet)


def recover_r25(directory):
    original = directory.parents[2] / ORIGINAL / "1" / "execution"
    receipt = read(original / "execution.json")
    assert receipt["status"] == "EXITED" and receipt["exit_code"] == 1
    source = read(original / "script-source.json")
    assert (source["commit"], source["name"]) == (ORIGINAL_SHA, "ep64/reduce_stage_pairs.py")
    with (original / "stdout.log").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.startswith("{"):
                row = json.loads(line)
                if row.get("run") == PAIRS["r25"][1][0]:
                    return projection(row, "r25")
    raise ValueError("R25 completed summary absent from the original stdout archive")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = parser.parse_args()
    directory = args.args_file.parent
    mode = read(args.args_file).get("trial", "both")
    assert mode in ("r25", "r26", "both")
    result = {}
    if mode in ("r25", "both"):
        result["r25"] = recover_r25(directory)
    if mode in ("r26", "both"):
        result["r26"] = projection(inspect_trial(directory, "r26"), "r26")
    out = json.dumps(result, separators=(",", ":"), allow_nan=False)
    assert len(out.encode("utf-8")) < 16000
    print(out)
