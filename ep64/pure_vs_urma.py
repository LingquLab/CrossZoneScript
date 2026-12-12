"""Compare a qualified pure MTE kernel with V0 and measure its skewed routing."""
import argparse
import json
import os
from pathlib import Path

from full_route_reduce import make_plan as full_route
from native_gmm2_ready import make_plan as gmm2_ready, R18
from native_pair_status import snapshot
from native_receive_owners import make_plan as receive_owners, wait_for_previous
from native_return_dest import make_plan as return_dest, previous_winner
from reduce_window import followup, make_screen
from simd_bs64 import run_phase

R19 = ("native-gmm2-ready-0cef484-r19", "0cef484e2a2dd6867d6ff36869fba0203ed8915e", "single-ready-native-mte")


def comparison(cluster, runs):
    qualified = previous_winner(runs, (R18, R19))
    if not qualified:
        return None
    original_plan, _, _ = make_screen(cluster)
    urma = next(case for case in original_plan["comparison"] if case["route"] is None and case["kind"] == "latency")
    for make in (receive_owners, full_route, return_dest, gmm2_ready):
        screen, historical, candidate = make(cluster)
        if screen["candidate"] == qualified["candidate"]:
            break
    else:
        raise ValueError("Unknown qualified candidate")
    first = snapshot(runs, screen["run"], screen["candidate"], candidate["label"])
    assert first["saved_bs64_us"]["p50"] >= 2
    sizes = [32, 64, 128]
    def case(route, workload, kind="latency"):
        return dict(route, kind=kind, routing=workload, bs=sizes, label=workload + "-" + route["label"])

    cases = [case(candidate, "balanced"), case(urma, "balanced"),
             case(historical, "skew"), case(candidate, "skew"),
             case(historical, "skew", kind="timer"), case(candidate, "skew", kind="timer")]
    plan = followup(screen, "urma-and-skew", cases, 38757)
    stage = first["stages"]["screen"]["stage"]
    assert stage in {"complete", "failed:comparison"}
    plan.update(built_stage=stage, after_terminal=[stage])
    return plan, qualified


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    active = args.args_file.parent
    wait_for_previous(active, "ep64-native-gmm2-ready-0cef484-r19")
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    cluster = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
    selected = comparison(cluster, runs)
    if selected is None:
        outcomes = {}
        for make in (receive_owners, full_route, return_dest, gmm2_ready):
            screen, original, candidate = make(cluster)
            outcomes[screen["run"]] = snapshot(runs, screen["run"], screen["candidate"], candidate["label"])
        print(json.dumps(dict(stage="pure-mte-target-open", trials=outcomes)))
    else:
        plan, qualified = selected
        state = run_phase(plan, active)
        print(json.dumps(dict(stage=state["stage"], pure_mte=qualified, latency_us=state["latency_us"],
                              correctness=state["correctness"], skew_bandwidth={
                                  label: {bs: v["fleet"] for bs, v in sizes.items()} for label, sizes in state["timer"].items()})))
