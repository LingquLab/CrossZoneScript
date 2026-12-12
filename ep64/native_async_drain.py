"""Isolate AIV1's scalar wait on native MTE and compare protocol-11 core traces with V0."""
import argparse
import json
import os
from pathlib import Path

from native_receive_owners import run
from reduce_window import followup, gain, make_screen
from simd_bs64 import run_phase

PREVIOUS = "ep64-qualified-mte-v0-and-skew"
RUN = "native-async-drain-079d38a-r20"


def make_plan(cluster):
    plan, historical, _ = make_screen(cluster)
    folder = "/tmp/dg-" + RUN
    urma = next(c for c in plan["comparison"] if c["kind"] == "latency" and c["route"] is None)
    matched = dict(historical, label="matched-native-mte", checkout=folder + "-control-src",
                   cache=folder + "/jit-matched", kernel_sha256=urma["kernel_sha256"])
    candidate = dict(matched, label="async-drain-native-mte", checkout=folder + "-src",
                     cache=folder + "/jit-drain", kernel_sha256="3e95455fa49db2e4cc47ccd3e1a2140e222a1936ca10cac7c8c65ad2218912de")
    urma = dict(urma, cache=folder + "/jit-v0")
    historical = dict(historical, cache=folder + "/jit-native")
    plan["simd_headers"][candidate["kernel_sha256"]] = plan["simd_headers"][historical["kernel_sha256"]]
    plan.update(run=RUN, source_dir=RUN + "-src", master_port=38771,
                after_run="routed-prefetch-2fa2c1b-r15", source_revision="2fa2c1b38941cded26d589e70e9c99dbd0374fb7",
                candidate="079d38aae102a6990cb10bfcaa587dc592035670",
                candidate_archive_sha256="6292e56c72411f06360f73082fddf0366027b1ea03e900c9f21bbda5afb71447",
                control_build=dict(revision="3d6a0a44f5b36a5253720e0ee5f4b1cef473e5a9",
                                   archive_sha256="81c2df3b3428ad98cd87149acffd24d2506f35c3ff293635216811fabc3704f3"),
                comparison=[dict(c, kind="latency") for c in (historical, candidate, urma)],
                timer_routes=[matched, candidate, urma], matched_bs64_windows=True)
    return plan, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    cluster = json.loads(args.args_file.read_text(encoding="utf-8-sig"))
    directory = args.args_file.parent
    try:
        run(cluster, directory, make_plan, PREVIOUS)
    except SystemExit:
        # Recover diagnostic traces separately if profiling failed before the timer phase.
        runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
        saved = runs / RUN / "state.json"
        if (runs / (RUN + "-timers") / "state.json").is_file() or not saved.is_file():
            raise
        screen, _, candidate = make_plan(cluster)
        state = json.loads(saved.read_text(encoding="utf-8-sig"))
        if state["candidate"] != screen["candidate"] or state["stage"] not in ("complete", "failed:comparison"):
            raise
        eligible = [c for c in screen["timer_routes"] if c != candidate or c["label"] in state["correctness"]]
        recovery = followup(screen, "trace-recovery", [dict(c, kind="timer", bs=[64]) for c in eligible], 38783)
        recovery.update(built_stage=state["stage"], after_terminal=[state["stage"]])
        traces = run_phase(recovery, directory)
        print(json.dumps(dict(archive=recovery["run"], timer=traces["timer"])), flush=True)
        raise
    screen, historical, candidate = make_plan(cluster)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    skew_path = runs / (RUN + "-skew") / "state.json"
    if skew_path.is_file():
        skew = json.loads(skew_path.read_text(encoding="utf-8-sig"))
        label = candidate["label"]
        assert skew["candidate"] == screen["candidate"] and skew["stage"] == "complete"
        assert skew["correctness"][label] == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[32,64,128], routing="skew")
        for suffix, sizes in (("reverse", {"32","64","128"}), ("outer", {"32","128"})):
            paired = json.loads((runs / (RUN + "-" + suffix) / "state.json").read_text(encoding="utf-8-sig"))
            gains = gain(paired, label)
            assert paired["candidate"] == screen["candidate"] and set(gains) == sizes and min(gains.values()) >= 2
        matched, _, urma = screen["timer_routes"]
        cases = []
        for routing, endpoints in (("balanced", (candidate, urma)), ("skew", (candidate, historical))):
            for kind in ("latency", "timer"):
                for endpoint in endpoints:
                    if kind == "timer" and endpoint == historical:
                        endpoint = matched
                    cases.append(dict(endpoint, label=routing+"-"+endpoint["label"], routing=routing, kind=kind, bs=[32,64,128]))
        sweep = followup(screen, "urma-skew", cases, 38784)
        stage = json.loads((runs / RUN / "state.json").read_text(encoding="utf-8-sig"))["stage"]
        sweep.update(built_stage=stage, after_terminal=[stage])
        result = run_phase(sweep, directory)
        print(json.dumps(dict(archive=sweep["run"], latency_us=result["latency_us"], correctness=result["correctness"],
                              fleet={tag:{bs:value["fleet"] for bs,value in batches.items()} for tag,batches in result["timer"].items()})))
