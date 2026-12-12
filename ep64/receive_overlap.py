"""Read BS64 sender/receiver overlap from committed EP64 timer captures."""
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
    groups = defaultdict(lambda: defaultdict(list))
    opener = gzip.open if path.suffix == ".gz" else open
    families = {"KERNEL_TIMING", "AIC_GMM2_ISSUE", "AIC_SHARED_GMM2_ISSUE", "AIV_SHARED_GMM2_WAIT",
                "AIV_COMBINE_BLOCK", "AIV_COMBINE_URMA_SEND", "AIV_COMBINE_CQE_WAIT",
                "AIV_COMBINE_MTE_DRAIN", "AIV_FINAL_REDUCE_POLL", "AIV_REDUCE_ISSUE", "AIV1_SCHED_POLL"}
    with opener(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["rank"]) == rank
            tag = row["family"]
            if tag not in families:
                continue
            start, end = int(row["start_cycle"]), int(row["end_cycle"])
            if tag == "AIV_COMBINE_BLOCK":
                end = int(row.get("producer_end_cycle") or end)
            assert end >= start
            groups[int(row["core"])][tag, row["lane"]].append((start, end))
    assert set(groups) == set(range(32))
    return {str(core): core_metrics(events) for core, events in groups.items()}


def core_metrics(events):
    result = {}
    kernel = [window for (family, _), windows in events.items() if family == "KERNEL_TIMING" for window in windows]
    doorbells = events.get(("AIV_COMBINE_URMA_SEND", "AIV1"), [])
    sends = doorbells + events.get(("AIV_COMBINE_BLOCK", "AIV1"), [])
    credits = events.get(("AIV_SHARED_GMM2_WAIT", "AIV1"), [])
    shared = events.get(("AIC_SHARED_GMM2_ISSUE", "AIC"), [])
    if shared and len(credits) == len(shared):
        result["last_shared_issue_to_credit"] = max(e for _, e in credits) - max(e for _, e in shared)
    if doorbells:
        last_doorbell = max(e for _, e in doorbells)
        polls = events.get(("AIV_FINAL_REDUCE_POLL", "AIV1"), [])
        cqe = events.get(("AIV_COMBINE_CQE_WAIT", "AIV1"), [])
        # The final checkpoint is polled from inside combine_reduce. Earlier synchronous retirements
        # do not establish when the software observed the final completion.
        final_cqe = [e for s, e in cqe if s >= last_doorbell and any(a <= s <= e <= b for a, b in polls)]
        if final_cqe:
            observed = max(final_cqe)
            result["doorbell_to_observed_cqe"] = observed - last_doorbell
            issues = events.get(("AIV_REDUCE_ISSUE", "AIV1"), [])
            result["reduce_issues_after_doorbell_before_cqe"] = sum(last_doorbell <= s < observed for s, _ in issues)
            result["credits_after_doorbell_before_cqe"] = sum(last_doorbell <= e < observed for _, e in credits)
            if issues:
                result["first_reduce_minus_last_doorbell"] = min(s for s, _ in issues) - last_doorbell
    if kernel:
        origin = min(start for start, _ in kernel)
        result["core_span"] = max(end for _, end in kernel) - origin
        if sends:
            first_send = min(start for start, _ in sends)
            result["first_send_from_core_start"] = first_send - origin
            result["last_submit_from_core_start"] = max(end for _, end in sends) - origin
            polls = events.get(("AIV1_SCHED_POLL", "AIV1"), [])
            result["sched_poll_before_first_send_AIV1"] = sum(
                max(0, min(end, first_send) - max(start, origin)) for start, end in polls)
        for family, lane, key in (("AIC_GMM2_ISSUE", "AIC", "last_gmm2_issue"),
                                  ("AIV_SHARED_GMM2_WAIT", "AIV1", "last_shared_credit")):
            marks = events.get((family, lane), [])
            if marks:
                result[key] = max(end for _, end in marks) - origin
    for lane in ("AIV0", "AIV1"):
        issues = events.get(("AIV_REDUCE_ISSUE", lane), [])
        polls = events.get(("AIV_FINAL_REDUCE_POLL", lane), [])
        if not polls:
            continue
        result["issue_count_" + lane] = len(issues)
        if kernel:
            result["poll_start_from_core_start_" + lane] = min(start for start, _ in polls) - origin
        if issues:
            first = min(begin for begin, _ in issues)
            if kernel:
                result["first_issue_from_core_start_" + lane] = first - origin
            result["poll_start_to_first_issue_" + lane] = first - min(begin for begin, _ in polls)
        if lane != "AIV1" or not issues:
            continue
        if sends:
            last = max(end for _, end in sends)
            result["last_submit_to_first_issue_AIV1"] = first - last
            result["last_submit_to_poll_end_AIV1"] = max(end for _, end in polls) - last
            if credits:
                result["last_shared_credit_minus_last_submit_AIV1"] = max(end for _, end in credits) - last
            drains = events.get(("AIV_COMBINE_MTE_DRAIN", lane), [])
            if drains:
                result["first_issue_minus_last_drain_end_AIV1"] = first - max(end for _, end in drains)
        cqe = events.get(("AIV_COMBINE_CQE_WAIT", lane), [])
        observed = [(max(s, ps), min(e, pe)) for s, e in cqe for ps, pe in polls if max(s, ps) < min(e, pe)]
        if observed:
            result["observed_cqe_with_issue"] = int(any(a < e and end > s for a, end in issues for s, e in observed))
        drain = events.get(("AIV_COMBINE_MTE_DRAIN", lane), [])
        if drain:
            result["first_issue_before_drain_start"] = int(first < min(s for s, _ in drain))
            result["scalar_drain_time"] = sum(end - start for start, end in drain)
    return result


def scan_node(node, fixtures, batch=64):
    answer = {}
    for label, folder in fixtures.items():
        case, = Path(folder).glob(f"case*_bs{batch}_shared1")
        ranks = {}
        for rank in range(8 * node, 8 * node + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            ranks[rank] = read_rank(path if path.is_file() else path.with_suffix(""), rank)
        answer[label] = ranks
    return answer


def summarize(cores):
    columns = defaultdict(list)
    for fields in cores.values():
        for name, value in fields.items():
            columns[name].append(value)
    out = {}
    for name, values in columns.items():
        if name in ("reduce_issues_after_doorbell_before_cqe", "credits_after_doorbell_before_cqe"):
            out[name] = {"lanes": len(values), "lanes_with_events": sum(v > 0 for v in values),
                         "events": sum(values)}
        elif name.startswith("issue_count"):
            out[name] = {"lanes": len(values), "attempts": sum(values), "lanes_with_retries": sum(x > 1 for x in values)}
        elif name in ("first_issue_before_drain_start", "observed_cqe_with_issue"):
            out[name] = {"observed_lanes": len(values), "lanes_true": sum(values)}
        else:
            out[name] = {"lanes": len(values), "median_us": round(statistics.median(values) / 1000, 3)}
    return out


def collect():
    import resume
    from simd_bs64 import make_plan
    plan = make_plan(resume.cfg)
    assert (resume.cfg["run"], resume.cfg["candidate"], resume.cfg["base"]) == (plan["run"], plan["candidate"], plan["base"])
    archived = json.loads((resume.root / "hybrid-98e042a-r4" / "state.json").read_text(encoding="utf-8"))
    assert archived["base"] == plan["base"] and archived["candidate"] == "98e042a36257f26d5afca4278f3e724d791a51c0"
    assert "64" in archived["timer"]["upstream"]
    deadline = time.monotonic() + min(1200, int(resume.cfg.get("wait_seconds", 480)))
    path = resume.job / "state.json"
    while True:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if state:
            assert state["candidate"] == plan["candidate"] and state["base"] == plan["base"]
        stage = state.get("stage", "awaiting-state")
        ready = {k for k, sizes in state.get("timer", {}).items() if "64" in sizes}
        if {"simd-mte100", "deferred-mte100", "stagger-mte100"} <= ready or stage == "complete" or stage.startswith("failed:") or state.get("failures") or time.monotonic() >= deadline:
            break
        time.sleep(5)
    fixtures = {"archived-urma-v0": "/tmp/dg-hybrid-98e042a-r4/timer-upstream"}
    for case in plan["paired_routes"]:
        label = case["label"]
        if label in ready:
            fixtures[label] = resume.run_output + "/timer-" + label
    # Stagger latency failed in R13; its earlier completed R11 timer is a separate run.
    if "stagger-mte100" not in ready:
        prior = "gmm2-credit-ac8c9f0-bs64-r11"
        saved = json.loads((resume.root / prior / "state.json").read_text(encoding="utf-8"))
        assert saved["candidate"] == plan["source_revision"] and saved["base"] == plan["base"]
        if "64" in saved.get("timer", {}).get("stagger-mte100", {}):
            fixtures["r11-stagger"] = "/tmp/dg-" + prior + "/timer-stagger-mte100"
    program = Path(__file__).read_text(encoding="utf-8")
    resume.client = resume.connect()
    try:
        def fetch(node):
            cmd = shlex.join([resume.cfg["python"], "-c", program, "--node", str(node), json.dumps(fixtures)])
            rc, output = resume.run_node(node, resume.docker(cmd), 240)
            if rc:
                raise RuntimeError(f"BS64 timer read failed on node {node}, rc={rc}")
            return json.loads(output.strip().splitlines()[-1])
        nodes = resume.many(fetch)
    finally:
        resume.client.close()
    by_version = {}
    for label in fixtures:
        cores = {(int(r), int(c)): fields for node in nodes for r, items in node[label].items() for c, fields in items.items()}
        assert set(cores) == {(rank, core) for rank in range(64) for core in range(32)}
        by_version[label] = cores
    paired = {}
    for before, after in (("stagger-mte100", "deferred-mte100"), ("deferred-mte100", "simd-mte100")):
        if before not in by_version or after not in by_version:
            continue
        fields = {}
        for name in ("last_submit_to_first_issue_AIV1", "poll_start_to_first_issue_AIV0", "poll_start_to_first_issue_AIV1",
                     "last_submit_to_poll_end_AIV1"):
            diffs = [by_version[after][key][name] - old[name] for key, old in by_version[before].items()
                     if name in old and name in by_version[after][key]]
            if diffs:
                fields[name] = {"pairs": len(diffs), "median_delta_us": round(statistics.median(diffs) / 1000, 3)}
        paired[after + "_minus_" + before] = fields
    current = resume.root / "reduce-window-f0a8767-r14" / "state.json"
    running = json.loads(current.read_text(encoding="utf-8")) if current.is_file() else {}
    if running:
        assert running["candidate"] == "f0a87672879909c0bad2d684fc59cc52d0a9cc20" and running["base"] == plan["base"]
    print(json.dumps({"stage": stage, "latency_us": state.get("latency_us", {}), "correctness": state.get("correctness", {}),
                      "r14": {key: running.get(key) for key in ("stage", "latency_us", "correctness")},
                      "failed_cases": list(state.get("failures", {})), "core_windows": {k: summarize(v) for k, v in by_version.items()},
                      "paired_r13": paired}, separators=(",", ":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--node"]:
        batch = int(sys.argv[4]) if len(sys.argv) > 4 else 64
        print(json.dumps(scan_node(int(sys.argv[2]), json.loads(sys.argv[3]), batch), separators=(",", ":")))
    else:
        collect()
