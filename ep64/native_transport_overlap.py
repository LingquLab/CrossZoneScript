"""Read the R20 BS64 protocol-11 AIV1 timelines from the existing benchmark archives."""
import argparse
import json
import os
import shlex
import sys
import time
from pathlib import Path

import receive_overlap
from native_local_ready import R20
from native_saved_tail import BASE, distribution, read

RUN, CANDIDATE, DEFERRED = R20
MATCHED = "matched-native-mte"
URMA = "upstream-v0"
LABELS = (MATCHED, DEFERRED, URMA)
FIELDS = ("last_shared_issue_to_credit", "last_shared_credit_minus_last_submit_AIV1",
          "last_submit_to_first_issue_AIV1", "last_submit_to_poll_end_AIV1",
          "first_issue_from_core_start_AIV0", "first_issue_from_core_start_AIV1", "scalar_drain_time")


def read_state(runs, name):
    path = runs / name / "state.json"
    if path.is_file():
        state = read(path)
        assert (state["candidate"], state["base"]) == (CANDIDATE, BASE)
        return state
    return {}


def collect_nodes(nodes, labels):
    versions = {}
    for label in labels:
        cores = {}
        for node, report in enumerate(nodes):
            ranks = report[label]
            assert set(map(int, ranks)) == set(range(8 * node, 8 * node + 8))
            for rank, rows in ranks.items():
                assert set(map(int, rows)) == set(range(32))
                cores.update({(int(rank), int(core)): marks for core, marks in rows.items()})
        assert len(cores) == 64 * 32
        versions[label] = cores
    summaries = {label: receive_overlap.summarize(cores) for label, cores in versions.items()}
    paired = {}
    for before, after in ((MATCHED, DEFERRED), (MATCHED, URMA), (DEFERRED, URMA)):
        if before not in versions or after not in versions:
            continue
        fields = {}
        for name in FIELDS:
            deltas = [versions[after][core][name] - old[name] for core, old in versions[before].items()
                      if name in old and name in versions[after][core]]
            if deltas:
                fields[name] = distribution(deltas)
        paired[after + "_minus_" + before] = fields
    return summaries, paired


def main(args_file):
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    execution = args_file.parent.parents[2] / ("ep64-" + RUN) / "1" / "execution"
    deadline = time.monotonic() + 2400
    while True:
        for suffix in ("-timers", "-trace-recovery"):
            name = RUN + suffix
            state = read_state(runs, name)
            ready = [label for label in LABELS if "64" in state.get("timer", {}).get(label, {})]
            if state:
                break
        receipt_path = execution / "execution.json"
        status = read(receipt_path)["status"] if receipt_path.is_file() else "awaiting-receipt"
        if len(ready) == len(LABELS) or status not in ("awaiting-receipt", "STARTING", "RUNNING") or time.monotonic() >= deadline:
            break
        time.sleep(10)
    report = dict(candidate=CANDIDATE, base=BASE, execution=status, timer_routes=ready,
                  complete_trace_set=len(ready) == len(LABELS),
                  trace_archive=name if state else None, trace_stage=state.get("stage"))
    for phase in (RUN, RUN + "-clock-retry"):
        screen = read_state(runs, phase)
        if screen:
            report[phase] = dict(stage=screen["stage"], failed=list(screen.get("failures", {})))
            for label, batch in screen.get("latency_us", {}).items():
                assert screen["correctness"][label] == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")
                report[phase][label] = batch["64"]
    if ready:
        manifest = execution / (name + ".json")
        plan = read(manifest)
        assert (plan["run"], plan["candidate"], plan["base"]) == (name, CANDIDATE, BASE)
        assert plan["matched_bs64_windows"] and all(state["timer"][label]["64"]["timer_protocol"] == 11 for label in ready)
        sys.argv = [sys.argv[0], "--args-file", str(manifest)]
        import resume
        program = Path(receive_overlap.__file__).read_text(encoding="utf-8")
        folders = {label: resume.run_output + "/timer-" + label for label in ready}
        def fetch(node):
            cmd = shlex.join([plan["python"], "-c", program, "--node", str(node), json.dumps(folders)])
            rc, output = resume.run_node(node, resume.docker(cmd), 180)
            if rc:
                raise RuntimeError(f"R20 timer read failed on node {node}, rc={rc}")
            return json.loads(output.strip().splitlines()[-1])
        resume.client = resume.connect()
        try:
            summaries, report["paired_core_delta_us"] = collect_nodes(resume.many(fetch), ready)
        finally:
            resume.client.close()
        keys = (*FIELDS, "reduce_issues_after_doorbell_before_cqe", "credits_after_doorbell_before_cqe",
                "first_reduce_minus_last_doorbell", "doorbell_to_observed_cqe", "first_issue_before_drain_start")
        report["core_windows"] = {label: {k: fields[k] for k in keys if k in fields} for label, fields in summaries.items()}
        report["fleet"] = {label: state["timer"][label]["64"]["fleet"] for label in ready}
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file)
