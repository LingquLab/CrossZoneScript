"""Read matched per-core evidence for a completed pair of EP64 pure-MTE timer captures."""
import csv
import gzip
import json
import shlex
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path


def read_rank(path, rank):
    opener = gzip.open if path.suffix == ".gz" else open
    groups = defaultdict(lambda: defaultdict(list))
    starts = []
    with opener(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["rank"]) == rank
            family, lane = row["family"], row["lane"]
            start, end = int(row["start_cycle"]), int(row["end_cycle"])
            if family == "KERNEL_TIMING":
                starts.append(start)
            elif family in ("AIC_SHARED_GMM2_ISSUE", "AIV_SHARED_GMM2_WAIT", "AIV_COMBINE_BLOCK",
                            "AIV_COMBINE_MTE_DRAIN", "AIV_REDUCE_ISSUE"):
                if family == "AIV_COMBINE_BLOCK":
                    end = int(row.get("producer_end_cycle") or end)
                groups[int(row["core"])][family, lane].append((start, end))
    assert starts and groups
    origin = min(starts)
    report = {}
    for core, events in groups.items():
        marks = {}
        for name, family, lane, column, select in (
            ("shared_issue_end", "AIC_SHARED_GMM2_ISSUE", "AIC", 1, max),
            ("shared_credit_end", "AIV_SHARED_GMM2_WAIT", "AIV1", 1, max),
            ("first_bank_start", "AIV_COMBINE_BLOCK", "AIV1", 0, min),
            ("last_bank_submit", "AIV_COMBINE_BLOCK", "AIV1", 1, max),
            ("drain_start", "AIV_COMBINE_MTE_DRAIN", "AIV1", 0, min),
            ("drain_end", "AIV_COMBINE_MTE_DRAIN", "AIV1", 1, max),
            ("first_reduce_aiv0", "AIV_REDUCE_ISSUE", "AIV0", 0, min),
            ("first_reduce_aiv1", "AIV_REDUCE_ISSUE", "AIV1", 0, min),
        ):
            samples = events.get((family, lane))
            if samples:
                marks[name] = select(item[column] for item in samples) - origin
        credits = events.get(("AIV_SHARED_GMM2_WAIT", "AIV1"), [])
        issued = events.get(("AIC_SHARED_GMM2_ISSUE", "AIC"), [])
        if credits and len(credits) == len(issued):
            marks["issue_to_credit"] = marks["shared_credit_end"] - marks["shared_issue_end"]
        if credits and "last_bank_submit" in marks:
            marks["credits_before_last_submit"] = sum(end - origin <= marks["last_bank_submit"] for _, end in credits)
        if "drain_end" in marks:
            marks["drain_duration"] = marks["drain_end"] - marks["drain_start"]
        report[core] = marks
    return report


def read_node():
    folder, batch, node, *labels = sys.argv[2:]
    report = {}
    for label in labels:
        case, = (Path(folder) / ("timer-" + label)).glob(f"case*_bs{batch}_shared1")
        cores = {}
        for rank in range(int(node) * 8, (int(node) + 1) * 8):
            path = case / f"rank{rank:04d}_timer.csv"
            if not path.is_file():
                path = path.with_suffix(".csv.gz")
            cores[rank] = read_rank(path, rank)
        report[label] = cores
    print(json.dumps(report, separators=(",", ":")))


def compare(versions, labels, parent_rank):
    parent, changed = (versions[label] for label in labels)
    assert set(parent) == set(changed) == {str(i) for i in range(64)}
    observations = defaultdict(list)
    for rank, cores in parent.items():
        assert set(cores) == set(changed[rank])
        for core, before in cores.items():
            after = changed[rank][core]
            for name in before.keys() & after.keys():
                observations[name].append((before[name], after[name]))
    paired = {}
    for name, pairs in sorted(observations.items()):
        if name == "credits_before_last_submit":
            paired[name] = {"n": len(pairs), "parent": sum(a for a, b in pairs),
                            "changed": sum(b for a, b in pairs)}
            continue
        values = [b - a for a, b in pairs]
        paired[name] = {"n": len(values), "median_delta_us": round(statistics.median(values) / 1000, 3),
                        "earlier_or_shorter": sum(value < 0 for value in values)}
    parent_cores = parent[str(parent_rank)]
    examples = {}
    for field in ("shared_credit_end", "first_reduce_aiv1"):
        eligible = [(marks[field], int(core)) for core, marks in parent_cores.items() if field in marks]
        if eligible:
            _, core = max(eligible)
            examples[str(core)] = {}
            for label in labels:
                stamps = versions[label][str(parent_rank)][str(core)]
                examples[str(core)][label] = {
                    key: value if key == "credits_before_last_submit" else round(value / 1000, 3)
                    for key, value in stamps.items()}
    return {"paired_changed_minus_parent": paired, "examples_rank": parent_rank, "examples_by_core": examples}


def collect():
    import resume
    cfg = resume.cfg
    labels = cfg["timeline_labels"]
    assert len(labels) == 2 and len(resume.hosts) == 8 and cfg["bs"] == [64]
    path = resume.job / "state.json"
    deadline = time.monotonic() + min(cfg.get("wait_seconds", 600), 1800)
    while True:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if state:
            assert state["candidate"] == cfg["candidate"] and state["base"] == cfg["base"]
        stage = state.get("stage", "awaiting-state")
        timers = state.get("timer", {})
        ready = all("64" in timers.get(label, {}) for label in labels)
        if ready or stage == "complete" or stage.startswith("failed:") or state.get("failures") or time.monotonic() >= deadline:
            break
        time.sleep(5)
    results = {}
    for label, sizes in state.get("latency_us", {}).items():
        check = state["correctness"][label]
        assert check["ranks"] == 64 and check["bs"] == [64]
        p = sizes["64"]
        assert 0 < p["p50"] <= p["p95"]
        results[label] = p
    report = {"stage": stage, "candidate": state.get("candidate"), "correct_latency_us": results,
              "timer_available": list(timers), "waiting_for": state.get("detail") if stage == "waiting-for-64-cards" else None}
    failures = dict(state.get("failures", {}))
    if stage.startswith("failed:") and isinstance(state.get("detail"), list):
        failures.setdefault(stage, state["detail"])
    report["worker_exits"] = {name: [[item.get("node"), item.get("rc"),
        next((line[13:240] for line in item.get("diagnostic", []) if line.startswith("worker_phase=")), None)]
        for item in items if isinstance(item, dict)] for name, items in failures.items() if isinstance(items, list)}
    if ready:
        versions = {label: {} for label in labels}
        program = Path(__file__).read_text(encoding="utf-8")
        resume.client = resume.connect()
        try:
            def fetch(i):
                command = shlex.join([cfg["python"], "-c", program, "--node", resume.run_output, "64", str(i), *labels])
                rc, output = resume.run_node(i, resume.docker(command), 180)
                if rc:
                    raise RuntimeError(f"timer CSV read failed on node {i}, exit {rc}")
                return json.loads(output.strip().splitlines()[-1])
            for node in resume.many(fetch):
                for label in labels:
                    versions[label].update(node[label])
        finally:
            resume.client.close()
        report["fleet"] = {label: timers[label]["64"].get("fleet") for label in labels}
        report["timeline"] = compare(versions, labels, timers[labels[0]]["64"]["rank"])
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--node"]:
        read_node()
    else:
        collect()
