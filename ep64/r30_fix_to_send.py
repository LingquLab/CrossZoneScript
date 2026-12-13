"""Bound the time between routed GMM2 completion handling and native MTE sends at BS64."""
import argparse
import csv
import gzip
import json
import os
import shlex
import sys
from collections import defaultdict
from pathlib import Path

RUN = "native-gmm2-wave-ce6dcae-r30"
SHA = "ce6dcae472c5c31da96e90d69d3acf17c9e73ba3"
LABELS = ("probe-first-native-mte", "gmm2-wave-native-mte")
BLOCKS = range(6)
CORES = range(32)


def rank_windows(rows, rank):
    waits, issues, receipts, sends = (defaultdict(list) for _ in range(4))
    work = defaultdict(list)
    for row in rows:
        assert int(row["rank"]) == rank
        kind = row["family"]
        core = int(row["core"])
        start = int(row["start_cycle"])
        end = int(row["end_cycle"])
        if row["lane"] == "AIV1" and kind in ("AIV_DISPATCH_BLOCK", "AIV_SWIGLU_TILE", "AIV_SHARED_SWIGLU_TILE",
                                               "AIV_COMBINE_WAIT", "AIV_SHARED_GMM2_WAIT", "AIV_REDUCE_ISSUE"):
            work[core].append((start, int(row.get("producer_end_cycle") or end)))
        if kind == "AIC_GMM2_WAIT" and row["shared"] == "False":
            waits[core].append((start, end, int(row["m_block"])))
        elif kind == "AIC_GMM2_ISSUE":
            issues[core].append((start, end))
        elif kind == "AIV_COMBINE_WAIT":
            receipts[core].append((start, end))
        elif kind == "AIV_COMBINE_BLOCK":
            assert row["lane"] == "AIV1" and int(row["rows"]) == 1
            sends[core].append((start, int(row["producer_end_cycle"]), int(row["m_block"])))

    writes = defaultdict(list)
    first = {}
    for core in CORES:
        tagged, issued, retired = (sorted(items[core]) for items in (waits, issues, receipts))
        assert len(tagged) == len(issued) == len(retired)
        for (_, wait_end, block), (issue_start, issue_end), (fix_start, fix_end) in zip(tagged, issued, retired):
            assert wait_end <= issue_start <= issue_end and fix_start <= fix_end
            writes[block].append((issue_end, fix_end, core // 16))
        sends[core].sort()
        assert [b for _, _, b in sends[core]] == [b for b in BLOCKS for _ in range(2)]
        for start, end, block in sends[core]:
            assert start <= end
            first[block] = min(start, first.get(block, start))
    last_fix = {}
    out = []
    for block in BLOCKS:
        assert len(writes[block]) == 20
        issue = max(x for x, _, _ in writes[block])
        domain_ends = [[y for _, y, d in writes[block] if d == domain] for domain in (0, 1)]
        assert all(len(values) == 10 for values in domain_ends)
        low, high = (max(values) for values in domain_ends)
        fix = max(low, high)
        # Each AIV1 wait ends before its progress atomic. A sender needs all 20 contributions.
        assert fix <= first[block], (rank, block, fix - first[block])
        last_fix[block] = fix
        per_core = []
        for core in CORES:
            # Block 0 has no preceding MTE submission.
            prev = sends[core][2*block-1][1] if block else 0
            begin = min(fix, max(prev, min(low, high)))
            covered = 0
            cursor = begin
            for a, z in sorted(work[core]):
                stop = min(z, fix)
                covered += max(0, stop-max(cursor, a))
                cursor = max(cursor, stop)
            free = fix-begin-covered
            submit = sum(z-a for a, z, _ in sends[core][2*block:2*block+2])
            assert 0 <= free <= fix-begin and submit >= 0
            per_core.append((free, submit))
        out.append(dict(issue_to_last_fix=fix-issue, last_fix_to_first_submit=first[block]-fix,
                        domain_fix_gap=abs(low-high), lower_half_first=int(low<high), tie=int(low==high),
                        uncovered_cycles=sum(free for free, _ in per_core), submit_cycles=sum(s for _, s in per_core),
                        lanes_covering_two_submits=sum(free >= s and s > 0 for free,s in per_core)))
    gaps = [0, 0, 0]
    for core in CORES:
        for (_, end, prev), (start, _, block) in zip(sends[core], sends[core][1:]):
            assert end <= start
            if block == prev:
                continue
            cut = max(end, last_fix[block])
            peer = max(end, first[block])
            gaps[0] += cut - end
            gaps[1] += peer - cut
            gaps[2] += start - peer
    return dict(blocks=out, cross_gap_cycles=gaps)


def node_report(node, folders):
    result = {}
    for label in folders:
        case, = Path(folders[label]).glob("case*_bs64_shared1")
        samples = []
        for rank in range(8 * node, 8 * node + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            stream = gzip.open(path, "rt", newline="") if path.is_file() else path.with_suffix("").open(newline="")
            with stream:
                samples.append(rank_windows(csv.DictReader(stream), rank))
        result[label] = samples
    return result


def collect(directory, r31=False):
    from native_saved_tail import BASE, distribution, read
    from native_send_lookahead import CONTROL_SHA
    from reduce_stage_pairs import read_node

    trial, sha, labels = RUN, SHA, LABELS
    if r31:
        trial = "native-shard-poll-60e8fd9-r31"
        sha = "60e8fd96dc31d0ca9877815cda83d44821c9fa21"
        labels = ("probe-first-native-mte", "shard-poll-native-mte")
    run = trial + "-timers"
    manifest = directory.parents[2] / ("ep64-" + trial) / "1" / "execution" / (run + ".json")
    state = read(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / run / "state.json")
    cfg = read(manifest)
    assert (state["stage"], state["candidate"], cfg["run"], cfg["base"]) == ("complete", sha, run, BASE)
    assert cfg["candidate"] == sha and cfg["simd_parent_build"]["revision"] == CONTROL_SHA
    for label in labels:
        data = state["timer"][label]["64"]
        assert data["timer_protocol"] == 11 and data["fleet"]["mte_rows"] == 24576
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    script = Path(__file__).read_text(encoding="utf-8")
    folders = {label: resume.run_output + "/timer-" + label for label in labels}
    ranks = defaultdict(list)
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join([cfg["python"], "-c", script, "--node", str(node), "--folders", json.dumps(folders)])
            part, = read_node(resume, node, command)
            for label in labels:
                assert len(part[label]) == 8
                ranks[label].extend(part[label])
    finally:
        if resume.client is not None:
            resume.client.close()
    result = {}
    for label, samples in ranks.items():
        assert len(samples) == 64
        totals = tuple(map(sum, zip(*(row["cross_gap_cycles"] for row in samples))))
        fields = ("before_last_fix_observed", "last_fix_observed_to_first_peer_submit", "after_first_peer_submit")
        assert sum(totals) > 0
        blocks = []
        for b in BLOCKS:
            data = [row["blocks"][b] for row in samples]
            summary = {key: distribution([row[key] for row in data])
                       for key in ("issue_to_last_fix", "last_fix_to_first_submit", "domain_fix_gap")}
            for key in ("tie", "lower_half_first", "lanes_covering_two_submits"):
                summary[key] = sum(row[key] for row in data)
            for key in ("uncovered_cycles", "submit_cycles"):
                summary[key.replace("_cycles", "_mean_us_per_lane")] = round(sum(row[key] for row in data) / 2048 / 1000, 3)
            blocks.append(summary)
        result[label] = dict(cross_gap_cycle_pct={key: round(100*v/sum(totals), 2) for key, v in zip(fields, totals)}, blocks=blocks)
    return dict(run=run, candidate=sha, parent=CONTROL_SHA, bs=64, ranks=64, timing=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    parser.add_argument("--node", type=int)
    parser.add_argument("--folders")
    args = parser.parse_args()
    if args.node is None:
        request = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
        report = collect(args.args_file.parent, r31=request.get("r31", False))
    else:
        report = node_report(args.node, json.loads(args.folders))
    print(json.dumps(report, separators=(",", ":")))
