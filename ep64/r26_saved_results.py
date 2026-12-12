"""Recover R26 measurements from the archived manifests and state files."""
import argparse
import json
import math
import os
from pathlib import Path

from native_early_stage import RUN, CANDIDATE, TAIL_SHA
from native_saved_tail import BASE, read

LABEL = "early-stage-native-mte"
HIST = "historical-native-mte"
PARENT = "tail-meta-native-mte"
FLEET_FIELDS = ("nonself_payload_bytes", "first_send_to_kernel_end_us", "nonself_payload_GBs_per_rank")
CORE_FIELDS = ("last_submit_to_first_issue_AIV1", "last_submit_to_poll_end_AIV1", "scalar_drain_time")
PHASES = ("", "-clock-retry", "-reverse", "-outer", "-skew", "-timers", "-trace-recovery", "-urma-skew")


def phase_result(state, plan):
    assert (state["candidate"], state["base"]) == (CANDIDATE, BASE)
    assert (plan["candidate"], plan["base"], plan["simd_parent_build"]["revision"]) == (CANDIDATE, BASE, TAIL_SHA)
    result = {"complete": state["stage"] == "complete", "failed_cases": len(state.get("failures", {}))}
    checks = {}
    latency = {}
    timers = {}
    for case in plan["comparison"]:
        tag = case["label"]
        routing = case.get("routing", "balanced")
        assert routing in ("balanced", "skew")
        bare = tag.removeprefix(routing + "-")
        assert bare in (HIST, LABEL, PARENT, "upstream-v0", "matched-native-mte")
        sizes = case.get("bs", plan["bs"])
        assert set(sizes) <= {32, 64, 128}
        check = state["correctness"].get(tag)
        if check is not None:
            assert check == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=sizes, routing=routing)
            checks[tag] = sizes
        if case["kind"] == "latency" and tag in state["latency_us"]:
            assert tag in checks
            samples = state["latency_us"][tag]
            assert set(samples) == {str(b) for b in sizes}
            latency[tag] = {}
            for batch, row in samples.items():
                p50, p95 = row["p50"], row["p95"]
                assert 0 < p50 <= p95 and math.isfinite(p95)
                latency[tag][batch] = [p50, p95]
        if case["kind"] == "timer" and tag in state["timer"]:
            timers[tag] = {}
            for batch, row in state["timer"][tag].items():
                assert int(batch) in sizes and row["timer_protocol"] == 11
                fleet = row["fleet"]
                assert fleet["byte_count_source"] == "expert_recv_count"
                values = {name: fleet[name] for name in FLEET_FIELDS}
                assert all(math.isfinite(v) and v >= 0 for v in values.values())
                for name in CORE_FIELDS:
                    item = row.get("core_windows", {}).get(name)
                    if item is not None:
                        median = item["median_us"]
                        assert math.isfinite(median)
                        values[name] = median
                timers[tag][batch] = values
    if checks:
        result["reference_pass_64_ranks"] = checks
    if latency:
        result["p50_p95_us"] = latency
    if timers:
        result["protocol11"] = timers
    return result


def recover(directory, runs):
    execution = directory.parents[2] / ("ep64-" + RUN) / "1" / "execution"
    receipt = read(execution / "execution.json")
    assert receipt["status"] == "EXITED"
    result = dict(run=RUN, candidate=CANDIDATE, direct_parent=TAIL_SHA, phases={})
    for suffix in PHASES:
        name = RUN + suffix
        state_file = runs / name / "state.json"
        if not state_file.is_file():
            continue
        plan = read(execution / (name + ".json"))
        assert plan["run"] == name and (not suffix or plan["built_run"] == RUN)
        result["phases"][suffix.lstrip("-") or "screen"] = phase_result(read(state_file), plan)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = parser.parse_args()
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    report = recover(args.args_file.parent, root)
    output = json.dumps(report, separators=(",", ":"), allow_nan=False)
    assert len(output.encode("utf-8")) < 24000
    print(output)
