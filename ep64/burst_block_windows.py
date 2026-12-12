"""Compare the boundaries of native MTE submissions recorded by R22."""
import csv
import gzip
import json
import os
import shlex
import sys
from collections import Counter, defaultdict
from pathlib import Path


def read_rank(path, rank):
    opener = gzip.open if path.suffix == ".gz" else open
    blocks = defaultdict(list)
    credits = defaultdict(list)
    issues = defaultdict(list)
    starts = {}
    with opener(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["rank"]) == rank
            if row["lane"] != "AIV1":
                continue
            core = int(row["core"])
            if row["family"] == "KERNEL_TIMING":
                assert core not in starts
                starts[core] = int(row["start_cycle"])
            elif row["family"] == "AIV_COMBINE_BLOCK":
                block = int(row["m_block"])
                rows = int(row["rows"])
                start, end = int(row["start_cycle"]), int(row["producer_end_cycle"])
                assert rows > 0 and end >= start
                blocks[core].append((start, end, block, rows))
            elif row["family"] == "AIV_SHARED_GMM2_WAIT":
                credits[core].append(int(row["end_cycle"]))
            elif row["family"] == "AIV_REDUCE_ISSUE":
                issues[core].append(int(row["start_cycle"]))
    report = {}
    for core, events in blocks.items():
        events.sort()
        gaps = [cur[0] - prev[1] for prev, cur in zip(events, events[1:])]
        assert all(g >= 0 for g in gaps)
        row_layout = [(block, rows) for _, _, block, rows in events]
        assert len({block for block, _ in row_layout}) == len(row_layout)
        first, last = events[0][0], events[-1][1]
        spans = sum(end - start for start, end, _, _ in events)
        assert last - first == spans + sum(gaps)
        origin = starts[core]
        assert origin <= first
        metrics = dict(block_span_sum=spans, inter_block_gap_sum=sum(gaps), first_to_last_submit=last-first,
                       first_send_start_from_lane_start=first-origin, last_submit_from_lane_start=last-origin)
        if credits[core]:
            metrics["last_credit_minus_last_submit"] = max(credits[core]) - last
            metrics["last_credit_from_lane_start"] = max(credits[core]) - origin
        if issues[core]:
            metrics["first_reduce_minus_last_submit"] = min(issues[core]) - last
            metrics["first_reduce_from_lane_start"] = min(issues[core]) - origin
        report[core] = (row_layout, metrics)
    return report


def remote_read(node, folder, labels):
    records = {}
    for label in labels:
        case, = (Path(folder) / ("timer-" + label)).glob("case*_bs64_shared1")
        ranks = {}
        for rank in range(8 * node, 8 * node + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            ranks[rank] = read_rank(path if path.is_file() else path.with_suffix(""), rank)
        records[label] = ranks
    return records


def paired(nodes, labels, expected_rows):
    from native_saved_tail import distribution
    totals = Counter()
    histograms = {label: Counter() for label in labels}
    deltas = defaultdict(list)
    paired_cores = 0
    for node, records in enumerate(nodes):
        ranks = set(range(8*node, 8*node + 8))
        assert all(set(map(int, records[tag])) == ranks for tag in labels)
        for rank in sorted(ranks):
            sides = [records[tag][str(rank)] for tag in labels]
            for tag, cores in zip(labels, sides):
                for core, (layout, _) in cores.items():
                    assert 0 <= int(core) < 32
                    for _, rows in layout:
                        totals[tag] += rows
                        histograms[tag][rows] += 1
            left, right = sides
            for core in left.keys() & right.keys():
                layout, before = left[core]
                other_layout, after = right[core]
                if layout != other_layout:
                    continue
                paired_cores += 1
                for key in before.keys() & after.keys():
                    deltas[key].append(after[key] - before[key])
    assert len(nodes) == 8 and all(totals[tag] == expected_rows[tag] for tag in labels)
    return dict(mte_rows=totals, blocks_by_actual_rows=histograms,
                cores_with_same_block_ids_and_rows=paired_cores,
                candidate_minus_matched_native={k: distribution(v) for k, v in deltas.items()})


def collect(directory):
    from native_receive_owners import wait_for_previous
    from native_saved_tail import BASE, R22, read
    run, revision, candidate = R22
    task = "ep64-" + run
    wait_for_previous(directory, task)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    execution = directory.parents[2] / task / "1" / "execution"
    ref = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")
    report = dict(candidate=revision, bs=64, phases={}, latency_us={})
    for suffix in ("", "-clock-retry", "-timers", "-trace-recovery"):
        name = run + suffix
        path = runs / name / "state.json"
        if not path.is_file():
            continue
        state = read(path)
        assert (state["candidate"], state["base"]) == (revision, BASE)
        report["phases"][name] = dict(stage=state["stage"], failures=list(state.get("failures", {})))
        for label, samples in state.get("latency_us", {}).items():
            if "64" in samples:
                assert state["correctness"][label] == ref
                report["latency_us"][label] = samples["64"]
        labels = ("matched-native-mte", candidate)
        timer = state.get("timer", {})
        if not all("64" in timer.get(tag, {}) for tag in labels):
            continue
        manifest = execution / (name + ".json")
        plan = read(manifest)
        assert (plan["run"], plan["candidate"], plan["matched_bs64_windows"]) == (name, revision, True)
        counts = {}
        for tag in labels:
            sample = timer[tag]["64"]
            assert sample["timer_protocol"] == 11
            fleet = sample["fleet"]
            assert fleet["mte_rows"] == fleet["payload_rows"]
            counts[tag] = fleet["mte_rows"]
        sys.argv = [sys.argv[0], "--args-file", str(manifest)]
        import resume
        source = Path(__file__).read_text(encoding="utf-8")
        def fetch(node):
            cmd = shlex.join([plan["python"], "-c", source, "--node", str(node), resume.run_output, *labels])
            rc, out = resume.run_node(node, resume.docker(cmd), 180)
            if rc:
                raise RuntimeError(f"R22 block timeline read failed on node {node}, rc={rc}")
            return json.loads(out.strip().splitlines()[-1])
        resume.client = resume.connect()
        try:
            report["block_windows"] = paired(resume.many(fetch), labels, counts)
        finally:
            resume.client.close()
        break
    timings = report["latency_us"]
    if candidate in timings:
        report["saved_us"] = {label: {q: round(timings[label][q] - timings[candidate][q], 3) for q in ("p50", "p95")}
                              for label in ("historical-native-mte", "full-route-native-mte") if label in timings}
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    if sys.argv[1] == "--node":
        print(json.dumps(remote_read(int(sys.argv[2]), sys.argv[3], sys.argv[4:]), separators=(",", ":")))
    else:
        assert sys.argv[1] == "--args-file"
        collect(Path(sys.argv[2]).parent)
