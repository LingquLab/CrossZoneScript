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
    for row in rows:
        assert int(row["rank"]) == rank
        kind = row["family"]
        core = int(row["core"])
        start = int(row["start_cycle"])
        end = int(row["end_cycle"])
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
            writes[block].append((issue_end, fix_end))
        sends[core].sort()
        assert [b for _, _, b in sends[core]] == [b for b in BLOCKS for _ in range(2)]
        for start, end, block in sends[core]:
            assert start <= end
            first[block] = min(start, first.get(block, start))
    last_fix = {}
    out = []
    for block in BLOCKS:
        assert len(writes[block]) == 20
        issue = max(x for x, _ in writes[block])
        fix = max(y for _, y in writes[block])
        # Each AIV1 wait ends before its progress atomic. A sender needs all 20 contributions.
        assert fix <= first[block], (rank, block, fix - first[block])
        last_fix[block] = fix
        out.append(dict(issue_to_last_fix=fix-issue, last_fix_to_first_submit=first[block]-fix))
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
    for label in LABELS:
        case, = Path(folders[label]).glob("case*_bs64_shared1")
        samples = []
        for rank in range(8 * node, 8 * node + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            stream = gzip.open(path, "rt", newline="") if path.is_file() else path.with_suffix("").open(newline="")
            with stream:
                samples.append(rank_windows(csv.DictReader(stream), rank))
        result[label] = samples
    return result


def collect(directory):
    from native_saved_tail import BASE, distribution, read
    from native_send_lookahead import CONTROL_SHA
    from reduce_stage_pairs import read_node

    run = RUN + "-timers"
    manifest = directory.parents[2] / ("ep64-" + RUN) / "1" / "execution" / (run + ".json")
    state = read(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / run / "state.json")
    cfg = read(manifest)
    assert (state["stage"], state["candidate"], cfg["run"], cfg["base"]) == ("complete", SHA, run, BASE)
    assert cfg["candidate"] == SHA and cfg["simd_parent_build"]["revision"] == CONTROL_SHA
    for label in LABELS:
        data = state["timer"][label]["64"]
        assert data["timer_protocol"] == 11 and data["fleet"]["mte_rows"] == 24576
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    script = Path(__file__).read_text(encoding="utf-8")
    folders = {label: resume.run_output + "/timer-" + label for label in LABELS}
    ranks = defaultdict(list)
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join([cfg["python"], "-c", script, "--node", str(node), "--folders", json.dumps(folders)])
            part, = read_node(resume, node, command)
            for label in LABELS:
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
        result[label] = dict(cross_gap_cycle_pct={key: round(100*v/sum(totals), 2) for key, v in zip(fields, totals)},
                             blocks=[{key: distribution([row["blocks"][b][key] for row in samples])
                                      for key in ("issue_to_last_fix", "last_fix_to_first_submit")} for b in BLOCKS])
    return dict(run=run, candidate=SHA, parent=CONTROL_SHA, bs=64, ranks=64, timing=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    parser.add_argument("--node", type=int)
    parser.add_argument("--folders")
    args = parser.parse_args()
    report = collect(args.args_file.parent) if args.node is None else node_report(args.node, json.loads(args.folders))
    print(json.dumps(report, separators=(",", ":")))
