"""Compare the bounded receive window with its parent and the two native routes."""
import argparse
import json
from pathlib import Path

from simd_bs64 import make_plan, run_phase


def upstream_v0(run):
    return dict(label="upstream-v0", route=None, checkout="/tmp/dg-hybrid-98e042a-r2/base",
                cache="/tmp/dg-" + run + "/jit-v0",
                kernel_sha256="e148b89f3c97b6618d82df0a5326cd4b6509f27633c96be1ad706114e653607b")


def make_screen(cluster):
    previous = make_plan(cluster)
    prior = {case["label"]: case for case in previous["paired_routes"]}
    run = "reduce-window-f0a8767-r14"
    folder = "/tmp/dg-" + run
    plan = {k: v for k, v in previous.items() if k not in ("paired_routes", "control_build")}
    historical = dict(prior["historical-native-mte"])
    parent = dict(prior["simd-mte100"])
    candidate = dict(label="window-mte100", route=100, checkout=folder + "-src", cache=folder + "/jit-window",
                     kernel_sha256="3bfc434d5405872285f022b0105ccb0a723e4d1399462aa167716aed12fb9002")
    urma = upstream_v0(run)
    plan.update(run=run, source_dir=run + "-src", after_run=previous["run"], after_terminal=["failed:comparison","complete"],
                source_revision=previous["candidate"], candidate="f0a87672879909c0bad2d684fc59cc52d0a9cc20",
                candidate_archive_sha256="5a0c38b7320aa845e17ab1d56db00b9b9ef554e481d69b3127b12e8179d1d9a9",
                master_port=38675)
    plan["simd_headers"][candidate["kernel_sha256"]] = plan["simd_headers"][parent["kernel_sha256"]]
    plan["simd_headers"][urma["kernel_sha256"]] = plan["simd_headers"][historical["kernel_sha256"]]
    plan["comparison"] = [dict(case, kind="latency") for case in (historical, candidate, parent, urma)]
    plan["comparison"] += [dict(case, kind="timer") for case in (candidate, urma)]
    return plan, historical, candidate


def gain(state, label="window-mte100", baseline="historical-native-mte"):
    times = state["latency_us"]
    return {bs: round(sample["p50"] - times[label][bs]["p50"], 3)
            for bs, sample in times[baseline].items()}


def followup(screen, suffix, cases, port):
    plan = {k: v for k, v in screen.items() if k != "candidate_archive_sha256"}
    plan.update(run=screen["run"] + "-" + suffix, built_run=screen["run"], built_stage="complete",
                after_run=screen["run"], after_terminal=["complete"], master_port=port, comparison=cases)
    return plan


def compare(plan, historical, candidate, directory):
    label = candidate["label"]
    screen = run_phase(plan, directory)
    result = {key: screen[key] for key in ("candidate", "base", "latency_us", "correctness")}
    result["gain_us"] = gain(screen, label)
    result["timer_bs64"] = screen["timer"]
    result["archive"] = plan["run"]
    if result["gain_us"]["64"] >= 2:
        reverse = followup(plan, "reverse", [dict(case, kind="latency", bs=[32,64,128])
                                             for case in (candidate, historical)], plan["master_port"] + 1)
        second = run_phase(reverse, directory)
        result["reverse"] = {"gain_us": gain(second, label), "latency_us": second["latency_us"], "archive": reverse["run"]}
        if min(result["reverse"]["gain_us"].values()) >= 2:
            outer = followup(plan, "outer", [dict(case, kind="latency", bs=[32,128])
                                              for case in (historical, candidate)], plan["master_port"] + 2)
            third = run_phase(outer, directory)
            result["outer"] = {"gain_us": gain(third, label), "latency_us": third["latency_us"], "archive": outer["run"]}
            if min(result["outer"]["gain_us"].values()) >= 2:
                skew = followup(plan, "skew", [dict(candidate, kind="check", routing="skew", bs=[32,64,128])], plan["master_port"] + 3)
                result["skew_correctness"] = run_phase(skew, directory)["correctness"]
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    compare(*make_screen(json.loads(args.args_file.read_text(encoding="utf-8-sig"))), args.args_file.parent)
