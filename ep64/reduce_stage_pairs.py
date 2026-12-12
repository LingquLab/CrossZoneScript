"""Read the BS64 direct-parent comparisons from the R25 and R26 archives."""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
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


def read_node(bench, node, command):
    from paramiko.ssh_exception import ChannelException
    for attempt in range(3):
        try:
            if bench.client is None:
                bench.client = bench.connect()
            rc, output = bench.run_node(node, bench.docker(command), 300)
            if rc:
                raise RuntimeError(f"BS64 timer archive read failed on node {node}, rc={rc}")
            return [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        except (ChannelException, EOFError, ConnectionResetError, TimeoutError) as exc:
            if isinstance(exc, ChannelException) and exc.code not in (2, 4):
                raise
            if attempt == 2:
                raise
            if bench.client is not None:
                bench.client.close()
                bench.client = None
            time.sleep(2 ** (attempt + 1))


def collect(bench, state, trials, directory):
    program = Path(receive_overlap.__file__).read_text(encoding="utf-8")
    labels = [trial[2] for trial in trials]
    folders = {label: bench.run_output + "/timer-" + label for label in labels}
    # Iterations of this diagnostic share completed nodes for the same pinned archive.
    cache_dir = directory.parents[1] / "reduce-stage-cache" / bench.cfg["run"]
    cache_dir.mkdir(parents=True, exist_ok=True)
    expected_cores = {str(i) for i in range(32)}

    nodes = []
    for node in range(8):
        cache = cache_dir / f"node-{node}.json"
        if cache.exists():
            parts = read(cache)
        else:
            programs = [[program, "--node", str(node), json.dumps(folders)]]
            programs.extend([bench.COLLECT, folders[label], "timer", str(node), "64"] for label in labels)
            commands = [shlex.join([bench.cfg["python"], "-c", *args]) for args in programs]
            parts = read_node(bench, node, "\n".join(["set -e", *commands]))
        core_rows, *rank_rows = parts
        expected = {str(node * 8 + offset) for offset in range(8)}
        assert set(core_rows) == set(labels) and len(rank_rows) == len(labels)
        assert all(set(core_rows[label]) == expected for label in labels)
        assert all(set(cores) == expected_cores for label in labels for cores in core_rows[label].values())
        for row in rank_rows:
            assert set(row["64"]) == expected
            assert all(v["rank"] == int(r) and v["timer_protocol"] == 11 for r, v in row["64"].items())
        if not cache.exists():
            pending = cache.with_suffix(".tmp")
            pending.write_text(json.dumps(parts, separators=(",", ":")), encoding="utf-8")
            pending.replace(cache)
        nodes.append((core_rows, dict(zip(labels, rank_rows))))
    ends, cores, finishes = {}, {}, {}
    for label in labels:
        cores[label] = {(int(rank), int(core)): fields for core_rows, _ in nodes for rank, rows in core_rows[label].items()
                        for core, fields in rows.items()}
        ranks = {int(r): entry for _, rows in nodes for r, entry in rows[label]["64"].items()}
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
        assert (plan["run"], plan["built_run"], plan["candidate"]) == (name, run, revision)
        assert plan["matched_bs64_windows"]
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
        resume.client = None
        try:
            report.update(trace_archive=name, **collect(resume, state, trials, directory))
        finally:
            if resume.client is not None:
                resume.client.close()
        break
    report["direct_pair_available"] = "trace_archive" in report
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    parser.add_argument("--trial", choices=PAIRS)
    args = parser.parse_args()
    if args.trial:
        print(json.dumps(inspect_trial(args.args_file.parent, args.trial), separators=(",", ":")), flush=True)
    else:
        for key, (_, trial) in PAIRS.items():
            wait_for_previous(args.args_file.parent, "ep64-" + trial[0])
            # The archived resume module binds its SSH configuration at import.
            subprocess.run([sys.executable, __file__, "--args-file", str(args.args_file), "--trial", key],
                           check=True, timeout=1200)
