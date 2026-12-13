"""Partition BS128 final-block row submissions on a single eight-rank worker."""
import csv
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path


ROW = "AIV_COMBINE_BLOCK"
LOAD = "AIV_COMBINE_MTE2_ISSUE"
STORE = "AIV_COMBINE_MTE3_ISSUE"
STAGES = ("row_prepare", "mte2_issue", "address_prepare", "mte3_issue", "after_mte3")


def rank_stages(records, rank):
    lanes = defaultdict(lambda: defaultdict(dict))
    for row in records:
        assert int(row["rank"]) == rank
        family = row["family"]
        if row["lane"] != "AIV1" or family not in (ROW, LOAD, STORE):
            continue
        if family == ROW:
            if int(row["m_block"]) != 5:
                continue
            assert int(row["rows"]) == 1
        index = int(row["local_index"])
        spans = lanes[int(row["core"])][family]
        assert index not in spans
        # A publication can extend end_cycle past the actual row submission.
        end = row["producer_end_cycle"] if family == ROW else row["end_cycle"]
        spans[index] = (int(row["start_cycle"]), int(end))

    assert set(lanes) == set(range(32))
    first, ends, pieces = [], {}, {}
    all_stages = dict.fromkeys(STAGES, 0)
    for core, events in lanes.items():
        assert set(events) == {ROW, LOAD, STORE}
        assert set(events[LOAD]) == set(events[STORE]) == set(range(4))
        assert set(events[ROW]) == set(range(20, 24))
        previous = 0
        for ordinal in range(4):
            start, end = events[ROW][20 + ordinal]
            bounds = (start, *events[LOAD][ordinal], *events[STORE][ordinal], end)
            assert previous <= start and all(a <= b for a, b in zip(bounds, bounds[1:]))
            stages = dict(zip(STAGES, (b-a for a, b in zip(bounds, bounds[1:]))))
            assert sum(stages.values()) == end - start
            for name, duration in stages.items():
                all_stages[name] += duration
            pieces[core, ordinal] = stages
            if ordinal == 0:
                first.append(start)
            previous = end
        ends[core] = previous
    core = max(ends, key=lambda c: (ends[c], -c))
    durations = [sum(pieces[core, i].values()) for i in range(4)]
    ordinal = durations.index(max(durations))
    return dict(rank=rank, core=core, position=ordinal + 1,
                rank_span=ends[core] - min(first), longest_submit=durations[ordinal],
                longest_stages=pieces[core, ordinal], all_stages=all_stages)


if __name__ == "__main__":
    node, folder = int(sys.argv[1]), Path(sys.argv[2])
    case, = folder.glob("case*_bs128_shared1")
    results = {}
    for rank in range(8 * node, 8 * node + 8):
        path = case / f"rank{rank:04d}_timer.csv.gz"
        stream = gzip.open(path, "rt", newline="") if path.exists() else path.with_suffix("").open(newline="")
        with stream:
            results[rank] = rank_stages(csv.DictReader(stream), rank)
    print(json.dumps(results))
