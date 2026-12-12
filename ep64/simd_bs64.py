"""Run the BS64 comparison of natural, staggered, deferred and SIMD pure MTE."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def make_plan(cluster):
    run = "simd-tail-ce9a369-bs64-r13"
    prefix = "/tmp/dg-" + run
    old_simd = "e1ea5441c85784434dd4ef7ea0ed567b95417b17d73242aeaaf2641806223990"
    simd = "29d95873631790a141d4212b645415a428c88ec7615dc06cef5e5e4961296a92"
    historical = "937dc69c14fa25d56d2e4e9cd215762b17353814244a71e7fea807e57647e776"
    stagger = "dd60fd4cc96acd6d4d3365de98bf02d1df24ca9e25410e6175d2490976ea6351"
    deferred = "0d0c881b66b82db5e1999bbf5b137b4a97534d9f54c000e9d37662a4fb57137f"
    new = "319e2b5fc66443ee94c0e49e26fbbaaa8ca6c49c62919287dd258fc127af8f5e"
    plan = {key: cluster[key] for key in ("nodes", "container", "jump", "port", "user", "python", "cann")}
    if len(plan["nodes"]) != 8 or len(set(plan["nodes"])) != 8:
        raise ValueError("This comparison uses eight distinct nodes")
    plan.update(
        run=run, source_dir=run + "-src", source_run="hybrid-98e042a-r1", baseline_build="hybrid-98e042a-r2",
        after_run="credit-ac8c9f0-bs64-r12", after_terminal=["complete"],
        source_revision="ac8c9f0b695f97c061db69c93db2ca9c29b0ec5d",
        base="d488218ad678a81497a6422849d03894a1886b1c",
        candidate="ce9a36983707b7a5b12c0de80ac5cff6688523d4",
        candidate_archive_sha256="801048d4583852e741a720850cc31fc28729ddd8d8e7ba43ee6b837a0d6f0b3d",
        control_build=dict(revision="3e5cff11f51c2b63fddd58101d9c4cb7c0b9f43d",
                           archive_sha256="04f5b49bc1af5713861df57486f25bf8202fd8bd7d04d5fde0250b409211ba7a"),
        bs=[64], ratios=[100], hccl_npu_ports="47000-47100", master_port=38673,
        check_before_timing=True, return_windows=True, stop_on_error=False,
        simd_headers={historical: old_simd, stagger: old_simd, deferred: old_simd, new: simd},
        paired_routes=[
            dict(label="historical-native-mte", route="native-mte", kernel_sha256=historical,
                 checkout="/tmp/dg-hybrid-native-mte-03a7fc0-r6-src", cache=prefix + "/jit-historical"),
            dict(label="simd-mte100", route=100, kernel_sha256=new, checkout=prefix + "-src", cache=prefix + "/jit-simd"),
            dict(label="deferred-mte100", route=100, kernel_sha256=deferred,
                 checkout=prefix + "-control-src", cache=prefix + "/jit-deferred"),
            dict(label="stagger-mte100", route=100, kernel_sha256=stagger,
                 checkout="/tmp/dg-stagger-e750aab-bs64-r10-src", cache=prefix + "/jit-stagger"),
        ],
    )
    return plan


def run_phase(plan, directory):
    manifest = directory / (plan["run"] + ".json")
    manifest.write_text(json.dumps(plan), encoding="utf-8")
    with (directory / (plan["run"] + ".log")).open("wb") as log:
        cmd = [sys.executable, str(Path(__file__).with_name("resume.py")), "--args-file", str(manifest)]
        rc = subprocess.call(cmd, stdout=log, stderr=subprocess.STDOUT)
    state_file = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / plan["run"] / "state.json"
    if not state_file.is_file():
        raise RuntimeError(f'{plan["run"]} exited {rc} before recording state')
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if rc:
        partial = {k: state.get(k) for k in ("stage", "candidate", "latency_us", "correctness")}
        partial["failed_cases"] = list(state.get("failures", {}))
        print(json.dumps(partial), file=sys.stderr)
        raise SystemExit(rc)
    if state["stage"] != "complete" or state["candidate"] != plan["candidate"]:
        raise RuntimeError("Incomplete paired comparison")
    return state


def reverse_plan(plan, state):
    timings = state["latency_us"]
    historical = timings["historical-native-mte"]["64"]
    new_cases = [case for case in plan["paired_routes"] if case["label"] in ("simd-mte100", "deferred-mte100")]
    winners = [case for case in new_cases if all(timings[case["label"]]["64"][p] < historical[p] for p in ("p50", "p95"))]
    if not winners:
        return
    best = min(winners, key=lambda case: timings[case["label"]]["64"]["p50"])
    reference = next(case for case in plan["paired_routes"] if case["label"] == "historical-native-mte")
    second = {k: v for k, v in plan.items() if k not in ("paired_routes", "control_build", "candidate_archive_sha256")}
    second.update(run=plan["run"] + "-reverse", built_run=plan["run"], built_stage="complete",
                  after_run=plan["run"], after_terminal=["complete"], master_port=38674,
                  comparison=[dict(best, kind="latency"), dict(reference, kind="latency")])
    return second


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = parser.parse_args()
    plan = make_plan(json.loads(args.args_file.read_text(encoding="utf-8-sig")))
    forward = run_phase(plan, args.args_file.parent)
    result = {k: forward[k] for k in ("candidate", "control_revision", "stage", "latency_us", "correctness")}
    result["timer_fleet"] = {label: version["64"].get("fleet") for label, version in forward["timer"].items()}
    result["archive"] = plan["run"]
    second = reverse_plan(plan, forward)
    if second:
        reverse = run_phase(second, args.args_file.parent)
        result["reverse"] = {k: reverse[k] for k in ("latency_us", "correctness")}
        result["reverse"]["archive"] = second["run"]
    print(json.dumps(result))
