"""Compare archived BS64 native MTE sender traces on matching ranks and cores."""
import argparse
import json
import math
import os
import shlex
import statistics
import sys
from pathlib import Path

import credit_timeline
from native_gmm2_ready import R18
from native_local_ready import R19, R20
from native_ready_burst import R21

BASE = "d488218ad678a81497a6422849d03894a1886b1c"
R22 = ("native-ready-burst-c8d5fdd-r22", "c8d5fdd3c7c540eeff0d6da66361890e9b707ef2", "ready-burst-native-mte")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def distribution(cycles):
    ordered = sorted(cycles)
    return dict(n=len(ordered), p50_us=round(statistics.median(ordered) / 1000, 3),
                p95_us=round(ordered[math.ceil(0.95 * len(ordered)) - 1] / 1000, 3))


def compare(nodes, labels, candidate_key="cached_dest"):
    cores = {}
    for label in labels:
        samples = {}
        for i, node in enumerate(nodes):
            ranks = node[label]
            assert set(map(int, ranks)) == set(range(8*i, 8*i+8))
            for rank, lanes in ranks.items():
                assert set(map(int, lanes)) == set(range(32))
                samples.update({(int(rank), int(core)): marks for core, marks in lanes.items()})
        assert len(samples) == 2048
        cores[label] = samples
    # BS64, shared1 and H5120 give one M block and 20 N blocks of width 256.
    # The trace records FIX credit before the corresponding shared-ready count update.
    for samples in cores.values():
        for rank in range(64):
            rows = [samples[rank, core] for core in range(32)]
            credits = [r["shared_credit_end"] for r in rows if "shared_credit_end" in r]
            if len(credits) == 5120 // 256:
                last_credit = max(credits)
                for marks in rows:
                    for lane in ("aiv0", "aiv1"):
                        key = "first_reduce_" + lane
                        if key in marks:
                            marks[key + "_from_rank_credit"] = marks[key] - last_credit
    output = {}
    for name, end, start in (("first_block_start_from_rank_start", "first_bank_start", None),
                             ("last_block_end_from_rank_start", "last_bank_submit", None),
                             ("last_block_end_to_first_reduce_AIV1", "first_reduce_aiv1", "last_bank_submit"),
                             ("last_block_end_to_last_shared_credit", "shared_credit_end", "last_bank_submit"),
                             ("last_shared_issue_to_last_credit", "issue_to_credit", None),
                             ("last_rank_credit_to_first_reduce_AIV0", "first_reduce_aiv0_from_rank_credit", None),
                             ("last_rank_credit_to_first_reduce_AIV1", "first_reduce_aiv1_from_rank_credit", None)):
        def available(marks):
            return end in marks and (start is None or start in marks)
        baseline, candidate = (cores[label] for label in labels)
        pairs = [k for k in baseline if available(baseline[k]) and available(candidate[k])]
        if not pairs:
            output[name] = {"n": 0}
            continue
        def values(samples):
            return [samples[k][end] - (samples[k][start] if start else 0) for k in pairs]
        before, after = values(baseline), values(candidate)
        output[name] = {"historical": distribution(before), candidate_key: distribution(after),
                        "paired_candidate_minus_historical": distribution([b-a for a,b in zip(before, after)])}
    return output


def later_states(runs, tasks):
    stages = {}
    for name, revision, label in (R19, R20, R21, R22):
        folder = tasks / ("ep64-" + name) / "1" / "execution"
        status = stages[name] = {"candidate": revision}
        if (folder / "execution.json").is_file():
            status["execution"] = read(folder / "execution.json")["status"]
        for suffix in ("", "-clock-retry", "-reverse", "-outer", "-skew", "-timers", "-trace-recovery"):
            path = runs / (name + suffix) / "state.json"
            if not path.is_file():
                continue
            state = read(path)
            assert state["candidate"] == revision and state["base"] == BASE
            phase = {"stage": state["stage"], "failed": list(state.get("failures", {}))}
            for route in ("historical-native-mte", label, "upstream-v0"):
                if route in state["latency_us"]:
                    assert state["correctness"][route]["ranks"] == 64
                    phase[route] = state["latency_us"][route]
            if suffix in ("-timers", "-trace-recovery"):
                for route, batches in state["timer"].items():
                    item = batches.get("64", {})
                    windows = item.get("core_windows", {})
                    if windows:
                        phase.setdefault("matched_bs64", {})[route] = {
                            key: windows[key] for key in ("scalar_drain_time", "last_shared_credit_minus_last_submit_AIV1",
                            "last_submit_to_first_issue_AIV1", "first_issue_minus_last_drain_end_AIV1",
                            "observed_cqe_with_issue") if key in windows}
            status[suffix.lstrip("-") or "screen"] = phase
    return stages


def main(args_file):
    tasks = args_file.parent.parents[2]
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    round_id = read(args_file).get("round", "r18")
    name, revision, candidate_label = {"r18": R18, "r19": R19}[round_id]
    manifest = tasks / ("ep64-" + name) / "1" / "execution" / (name + "-timers.json")
    plan = read(manifest)
    assert (plan["run"], plan["candidate"], plan["base"]) == (name + "-timers", revision, BASE)
    state = read(runs / plan["run"] / "state.json")
    labels = ["historical-native-mte", candidate_label]
    assert state["stage"] == "complete" and state["candidate"] == revision and state["base"] == BASE
    assert all(state["timer"][label]["64"]["fleet"]["mte_rows"] == 24576 for label in labels)
    # Import the existing transport with the exact manifest that produced these captures.
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    program = Path(credit_timeline.__file__).read_text(encoding="utf-8")
    def fetch(i):
        cmd = shlex.join([plan["python"], "-c", program, "--node", resume.run_output, "64", str(i), *labels])
        rc, output = resume.run_node(i, resume.docker(cmd), 180)
        if rc:
            raise RuntimeError(f"{name} timer read failed on node {i} (rc={rc})")
        return json.loads(output.strip().splitlines()[-1])
    resume.client = resume.connect()
    try:
        pairs = compare(resume.many(fetch), labels, "cached_dest" if round_id == "r18" else "single_ready")
    finally:
        resume.client.close()
    output = dict(candidate=revision, bs=64, ranks=64, next_trials=later_states(runs, tasks))
    output[round_id + "_block_end"] = "after_per_block_mte3_wait"
    output[round_id + "_pair"] = pairs
    print(json.dumps(output, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file)
