"""Measure native MTE submit windows and work observed between adjacent rows."""
import csv
import gzip
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path


FAMILIES = {
    "AIV_COMBINE_MTE_PREFETCH": "prefetch_submit", "AIV_COMBINE_WAIT": "routed_gmm2_credit",
    "AIV_SHARED_GMM2_WAIT": "shared_gmm2_credit", "AIV_SWIGLU_TILE": "swiglu_span",
    "AIV_SHARED_SWIGLU_TILE": "shared_swiglu_span", "AIV_DISPATCH_BLOCK": "dispatch_span",
    "AIV1_SCHED_POLL": "scheduler_poll_span", "AIV_REDUCE_ISSUE": "reduce_issue",
}


def union_length(intervals):
    length = 0
    end = None
    for a, b in sorted(intervals):
        length += b - (a if end is None else max(a, min(end, b)))
        end = b if end is None else max(end, b)
    return length


def scan_rank(path, rank, producer=None):
    rows = defaultdict(list)
    events = defaultdict(list)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["rank"]) == rank
            if producer is not None and row["lane"] == "AIC":
                if row["family"] == "KERNEL_TIMING":
                    producer["kernel_start"].append(int(row["start_cycle"]))
                elif row["family"] == "AIC_GMM2_ISSUE":
                    producer["issue_start"].append(int(row["start_cycle"]))
                    producer["issue_end"].append(int(row["end_cycle"]))
            if row["lane"] != "AIV1":
                continue
            core = int(row["core"])
            family = row["family"]
            start = int(row["start_cycle"])
            end = int(row.get("producer_end_cycle") or row["end_cycle"])
            assert end >= start
            if family == "AIV_COMBINE_BLOCK":
                assert int(row["rows"]) == 1
                rows[core].append((start, end, int(row["m_block"])))
            elif family in FAMILIES:
                events[core].append((start, end, FAMILIES[family]))
    return rows, events


def accumulate(core_rows, events, durations, coverage, first_row_by_block):
    ordered = sorted(core_rows)
    windows = [("submit", a, b) for a, b, _ in ordered]
    for (_, end, block), (start, _, next_block) in zip(ordered, ordered[1:]):
        assert start >= end
        windows.append(("same_block_gap" if next_block == block else "cross_block_gap", end, start))
        if next_block != block:
            # A peer core on this rank could only start its row after observing all block credits.
            ready = first_row_by_block[next_block]
            assert ready <= start
            windows.append(("cross_gap_after_observed_ready", max(end, ready), start))
    durations["first_to_last"].append(ordered[-1][1] - ordered[0][0])
    for kind, a, b in windows:
        durations[kind].append(b - a)
        clips = defaultdict(list)
        for lo, hi, name in events:
            if lo < b and hi > a:
                clips[name].append((max(a, lo), min(b, hi)))
        for name, parts in clips.items():
            coverage[kind][name] += union_length(parts)
        covered = union_length([p for parts in clips.values() for p in parts])
        coverage[kind]["outside_named_spans"] += b - a - covered


def first_rows(rows):
    first = {}
    for sequence in rows.values():
        for start, _, block in sequence:
            first[block] = min(start, first.get(block, start))
    return first


def rank_tail(rows, events, parent_lane=None):
    assert set(rows) == set(range(32))
    first = first_rows(rows)
    last = {core: max(end for _, end, _ in sequence) for core, sequence in rows.items()}
    tail = min(core for core, end in last.items() if end == max(last.values()))
    def metrics(core):
        durations = defaultdict(list)
        coverage = defaultdict(Counter)
        accumulate(rows[core], events[core], durations, coverage, first)
        cross = sum(durations["cross_block_gap"])
        ready = sum(durations["cross_gap_after_observed_ready"])
        busy = coverage["cross_gap_after_observed_ready"]
        send = sum(durations["submit"])
        same = sum(durations["same_block_gap"])
        lead = min(start for start, _, _ in rows[core]) - min(first.values())
        finish = last[core] - min(first.values())
        assert finish == lead + send + same + cross
        return dict(rank_first_to_last_submit=finish, rank_first_to_lane_first_submit=lead,
                    row_submit=send, same_block_gap=same, cross_block_gap=cross,
                    cross_gap_after_observed_ready=ready, ready_gap_routed_credit=busy["routed_gmm2_credit"],
                    ready_gap_shared_credit=busy["shared_gmm2_credit"], ready_gap_poll=busy["scheduler_poll_span"],
                    ready_gap_outside_named=busy["outside_named_spans"])
    result = dict(lane=tail, latest=metrics(tail))
    if parent_lane is not None:
        result["parent_lane"] = metrics(parent_lane) if parent_lane != tail else result["latest"]
    return result


def slow_senders(node, folders):
    assert len(folders) == 2
    cases = {}
    for tag, folder in folders.items():
        cases[tag], = Path(folder).glob("case*_bs64_shared1")
    ranks = {}
    for rank in range(8 * node, 8 * node + 8):
        tails = {}
        parent_lane = None
        for tag, case in cases.items():
            path = case / f"rank{rank:04d}_timer.csv.gz"
            rows, events = scan_rank(path if path.exists() else path.with_suffix(""), rank)
            tails[tag] = rank_tail(rows, events, parent_lane)
            parent_lane = tails[tag]["lane"]
        ranks[rank] = tails
    return ranks


def final_block(rows, events, batch):
    assert batch in (64,128) and set(rows) == set(range(32))
    tails = {core:sorted((s,e) for s,e,b in seq if b == 5) for core,seq in rows.items()}
    assert all(len(seq) == batch//32 for seq in tails.values())
    origin = min(seq[0][0] for seq in tails.values())
    last_core = max(tails, key=lambda i:(tails[i][-1][1],-i))
    rank_end = tails[last_core][-1][1]
    packed_end = max(seq[0][0] + sum(e-s for s,e in seq) for seq in tails.values())
    lane_leads, all_gaps = [], []
    for core,seq in tails.items():
        lead = seq[0][0]-origin
        lane_leads.append(lead)
        gaps = [(e,s) for (_,e),(s,_) in zip(seq,seq[1:])]
        assert all(s <= e for s,e in seq) and all(a<=b for a,b in gaps)
        all_gaps.extend(b-a for a,b in gaps)
    tail = tails[last_core]
    own_start = tail[0][0]
    prior_end = max(e for _,e,b in rows[last_core] if b == 4)
    assert prior_end <= own_start
    last_prev = max(origin,prior_end)
    own_gaps = [(e,s) for (_,e),(s,_) in zip(tail,tail[1:])]
    metrics = dict(rank_span=rank_end-origin, previous_block_remaining=max(0,prior_end-origin),
                   after_previous_to_first=own_start-last_prev, submits=sum(e-s for s,e in tail),
                   inter_row=sum(b-a for a,b in own_gaps), fixed_start_gap_savings=rank_end-packed_end)
    ordinal_durations = [e-s for s,e in tail]
    for pos,ticks in enumerate(ordinal_durations,1):
        metrics[f"submit_{pos}"] = ticks
    metrics["longest_submit"] = max(ordinal_durations)
    assert metrics["rank_span"] == sum(metrics[k] for k in ("previous_block_remaining","after_previous_to_first","submits","inter_row"))
    assert 0 <= metrics["fixed_start_gap_savings"] <= metrics["inter_row"]
    for name,windows in (("before_own_first",[(last_prev,own_start)]),("inter_row",own_gaps)):
        clips = defaultdict(list)
        for a,b in windows:
            for lo,hi,label in events[last_core]:
                start,end = max(a,lo),min(b,hi)
                if start < end:
                    clips[label].append((start,end))
        for family in ("scheduler_poll_span","routed_gmm2_credit","shared_gmm2_credit","swiglu_span","shared_swiglu_span"):
            metrics[name+"_"+family] = union_length(clips[family])
        metrics[name+"_outside_named"] = sum(b-a for a,b in windows)-union_length([x for intervals in clips.values() for x in intervals])
    return dict(metrics=metrics, lane_leads=lane_leads, all_gaps=all_gaps,
                last_core=last_core, longest_positions=[i for i,v in enumerate(ordinal_durations,1) if v==max(ordinal_durations)])


def final_block_nodes(node,folder,batches=(64,128)):
    result = {}
    for batch in batches:
        case, = Path(folder).glob(f"case*_bs{batch}_shared1")
        result[batch] = {}
        for rank in range(8*node,8*node+8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            rows,events = scan_rank(path if path.exists() else path.with_suffix(""),rank)
            result[batch][rank] = final_block(rows,events,batch)
    return result


def node_report(node, folders, batch_size=64):
    report = {}
    for tag, folder in folders.items():
        durations = defaultdict(list)
        coverage = defaultdict(Counter)
        prefetch_count = 0
        case, = Path(folder).glob(f"case*_bs{batch_size}_shared1")
        for rank in range(8 * node, 8 * node + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            producer = defaultdict(list)
            rows, events = scan_rank(path if path.exists() else path.with_suffix(""), rank, producer)
            assert set(rows) == set(range(32))
            first_row_by_block = first_rows(rows)
            assert len(producer["kernel_start"]) == 32
            assert set(first_row_by_block) == set(range(6))
            origin = min(producer["kernel_start"])
            durations["first_routed_gmm2_issue_from_rank_start"].append(min(producer["issue_start"]) - origin)
            durations["last_routed_gmm2_issue_end_from_rank_start"].append(max(producer["issue_end"]) - origin)
            for block, first in sorted(first_row_by_block.items()):
                durations[f"block_{block}_first_submit_from_rank_start"].append(first - origin)
            for core, sequence in rows.items():
                accumulate(sequence, events[core], durations, coverage, first_row_by_block)
                prefetch_count += sum(name == "prefetch_submit" for _, _, name in events[core])
        report[tag] = dict(durations=durations, coverage=coverage, prefetch_count=prefetch_count)
    return report


def summarize(nodes, tag, prefetch_enabled, batch_size=64):
    assert len(nodes) == 8
    durations = defaultdict(list)
    coverage = defaultdict(Counter)
    prefetch = 0
    for node in nodes:
        row = node[tag]
        prefetch += row["prefetch_count"]
        for kind, values in row["durations"].items():
            durations[kind].extend(values)
        for kind, values in row["coverage"].items():
            coverage[kind].update(values)
    row_count = 6 * 64 * batch_size
    assert len(durations["submit"]) == row_count and len(durations["first_to_last"]) == 2048
    assert len(durations["same_block_gap"]) + len(durations["cross_block_gap"]) == row_count - 2048
    assert len(durations["cross_gap_after_observed_ready"]) == len(durations["cross_block_gap"]) == 10240
    assert prefetch == (len(durations["same_block_gap"]) if prefetch_enabled else 0)
    result = {}
    for kind, values in durations.items():
        ordered = sorted(values)
        total = sum(values)
        result[kind] = dict(n=len(values), p50_us=round(statistics.median(values)/1000, 3),
                            p95_us=round(ordered[math.ceil(0.95 * len(values))-1]/1000, 3))
        if total and kind in coverage:
            result[kind]["percent_of_cycles_in_span"] = {
                key: round(100 * count / total, 2) for key, count in sorted(coverage[kind].items())}
    known_ready = sum(durations["cross_gap_after_observed_ready"])
    cross_gap = sum(durations["cross_block_gap"])
    assert 0 <= known_ready <= cross_gap and cross_gap > 0
    return dict(prefetch_events=prefetch, intervals=result,
                cross_gap_cycles_after_observed_ready_pct=round(100 * known_ready / cross_gap, 2))


if __name__ == "__main__":
    node, folders = int(sys.argv[1]), json.loads(sys.argv[2])
    if sys.argv[3:4] == ["--final-block"]:
        batches = tuple(map(int,sys.argv[4:])) or (64,128)
        assert set(batches) <= {64,128} and len(folders) == 1
        result = final_block_nodes(node,next(iter(folders.values())),batches)
    elif sys.argv[3:] == ["--rank-tail"]:
        result = slow_senders(node, folders)
    else:
        batch = int(sys.argv[3]) if len(sys.argv) == 4 else 64
        assert batch in (64,128)
        result = node_report(node, folders, batch)
    print(json.dumps(result, separators=(",", ":")))
