"""Read the BS64 direct-parent comparisons from the R25 and R26 archives."""
import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import receive_overlap
from native_receive_owners import wait_for_previous
from native_saved_tail import BASE, distribution, read
from qualified_expert_boundaries import R20, R25, R26
from reset_receiver_tail import LANES, lane_summary

PAIRS = {"r25": (R20, R25), "r26": (R25, R26)}
FIELDS = ("last_submit_to_first_issue_AIV1", "first_issue_from_core_start_AIV1",
          "last_submit_to_poll_end_AIV1", "first_issue_from_core_start_AIV0")
REFERENCE = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")


def paired_cores(before, after):
    expected = {(rank, core) for rank in range(64) for core in range(32)}
    assert before.keys() == after.keys() == expected
    result = {}
    for key in FIELDS:
        differences = [after[k][key] - before[k][key] for k in expected if key in before[k] and key in after[k]]
        result[key] = distribution(differences) if differences else {"n": 0}
    return result


def collect(bench, state, trials):
    program = Path(receive_overlap.__file__).read_text(encoding="utf-8")
    labels = [trial[2] for trial in trials]
    folders = {label: bench.run_output + "/timer-" + label for label in labels}

    def fetch(node, args):
        cmd = shlex.join([bench.cfg["python"], "-c", *args])
        rc, output = bench.run_node(node, bench.docker(cmd), 240)
        if rc:
            raise RuntimeError(f"BS64 timer archive read failed on node {node}, rc={rc}")
        return json.loads(output.strip().splitlines()[-1])

    nodes = bench.many(lambda node: fetch(node, [program, "--node", str(node), json.dumps(folders)]))
    ends, cores, finishes = {}, {}, {}
    for label in labels:
        cores[label] = {(int(rank), int(core)): fields for node in nodes for rank, rows in node[label].items()
                        for core, fields in rows.items()}
        samples = bench.many(lambda node: fetch(node, [bench.COLLECT, folders[label], "timer", str(node), "64"]))
        ranks = {int(r): entry for node in samples for r, entry in node["64"].items()}
        fleet = state["timer"][label]["64"]["fleet"]
        summary, ends[label] = lane_summary(ranks, fleet)
        finishes[label] = dict(last_reduce={lane: summary[lane] for lane in LANES},
                               last_reduce_to_kernel_end_us=summary["fleet_reduce_end_to_kernel_end_us"],
                               first_send_to_kernel_end_us=fleet["first_send_to_kernel_end_us"],
                               nonself_payload_bytes=fleet["nonself_payload_bytes"])
    parent, candidate = labels
    assert finishes[parent]["nonself_payload_bytes"] == finishes[candidate]["nonself_payload_bytes"] == 247726080
    rank_deltas = {lane: distribution([ends[candidate][r][i] - ends[parent][r][i] for r in range(64)])
                   for i, lane in enumerate(LANES)}
    for label in labels:
        last = max(max(pair) for pair in ends[label].values())
        ranks = [r for r, pair in ends[label].items() if max(pair) == last]
        finishes[label]["last_reduce_ranks"] = sorted(ranks)
        finishes[label]["candidate_minus_parent_finish_at_those_ranks_us"] = distribution(
            [max(ends[candidate][r]) - max(ends[parent][r]) for r in ranks])
    return dict(paired_core_delta_us=paired_cores(cores[parent], cores[candidate]),
                paired_rank_finish_delta_from_first_send_us=rank_deltas, fleet=finishes)


def inspect_trial(directory, key):
    trials = PAIRS[key]
    run, revision, label = trials[1]
    parent_run, parent_sha, parent = trials[0]
    execution = directory.parents[2] / ("ep64-" + run) / "1" / "execution"
    receipt = read(execution / "execution.json")
    assert receipt["status"] == "EXITED"
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    report = dict(run=run, candidate=revision, parent=parent_sha, stages={}, latency_us={})
    for suffix in ("", "-clock-retry", "-timers", "-trace-recovery"):
        name = run + suffix
        path = root / name / "state.json"
        if not path.is_file():
            continue
        state = read(path)
        assert (state["candidate"], state["base"]) == (revision, BASE)
        report["stages"][name] = state["stage"]
        for endpoint in (parent, label, "historical-native-mte"):
            if "64" in state.get("latency_us", {}).get(endpoint, {}):
                assert state["correctness"][endpoint] == REFERENCE
                report["latency_us"][endpoint] = state["latency_us"][endpoint]["64"]
        if not all("64" in state.get("timer", {}).get(tag, {}) for tag in (parent, label)):
            continue
        manifest = execution / (name + ".json")
        plan = read(manifest)
        assert plan["built_run"] == run and plan["candidate"] == revision and plan["matched_bs64_windows"]
        endpoints = {c["label"]: c for c in plan["comparison"] if c["kind"] == "timer"}
        assert all(endpoints[tag]["route"] == "native-mte" for tag in (parent, label))
        if key == "r26":
            assert plan["simd_parent_build"]["revision"] == parent_sha
            assert endpoints[parent]["checkout"] == "/tmp/dg-" + run + "-simd-parent-src"
        else:
            assert endpoints[parent]["checkout"] == "/tmp/dg-" + parent_run + "-src"
        parent_execution = directory.parents[2] / ("ep64-" + parent_run) / "1" / "execution"
        parent_plan = read(parent_execution / (parent_run + ".json"))
        assert parent_plan["candidate"] == parent_sha
        original, = (c for c in parent_plan["comparison"] if c["label"] == parent and c["kind"] == "latency")
        assert original["kernel_sha256"] == endpoints[parent]["kernel_sha256"]
        sys.argv = [sys.argv[0], "--args-file", str(manifest)]
        import resume
        resume.client = resume.connect()
        try:
            report.update(trace_archive=name, **collect(resume, state, trials))
        finally:
            resume.client.close()
        break
    report["direct_pair_available"] = "trace_archive" in report
    print(json.dumps(report, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    parser.add_argument("--trial", choices=PAIRS)
    args = parser.parse_args()
    if args.trial:
        inspect_trial(args.args_file.parent, args.trial)
    else:
        for key, (_, trial) in PAIRS.items():
            wait_for_previous(args.args_file.parent, "ep64-" + trial[0])
            # The archived resume module binds its SSH configuration at import.
            subprocess.run([sys.executable, __file__, "--args-file", str(args.args_file), "--trial", key],
                           check=True, timeout=1200)
