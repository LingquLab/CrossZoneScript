"""Measure credit-aware native MTE sends on top of the measured full-route SIMD path."""
import argparse
import json
import os
from pathlib import Path

from full_route_reduce import make_plan as full_route_plan
from native_async_drain import compare, matched_plan
from native_local_ready import R18, R19, R20
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner

PREVIOUS = "ep64-native-local-ready-ab6b542-r21"
R21 = ("native-local-ready-ab6b542-r21", "ab6b542b8d75f85da1e05fc686bc7f65af601f77", "local-ready-native-mte")


def simd_plan(cluster, name, revision, archive, label, header, port):
    plan, historical, candidate = matched_plan(cluster, name, revision, archive, label, header, port)
    r17, _, simd = full_route_plan(cluster)
    simd = dict(simd, cache="/tmp/dg-" + plan["run"] + "/jit-r17", kind="latency")
    urma = plan["timer_routes"][-1]
    simd_digest = r17["simd_headers"][simd["kernel_sha256"]]
    for case in (simd, candidate):
        plan["simd_headers"][case["kernel_sha256"]] = simd_digest
    plan["scheduler_headers"] = {c["kernel_sha256"]: "5e71477f3d1ac2c93df6dab99742e3ee946765492f1a185d558f108071fb7ba7"
                                 for c in plan["comparison"] + [simd]}
    plan["comparison"] = [c for c in plan["comparison"] if c["route"] is not None]
    plan["diagnostic_latency"] = [simd, dict(urma, kind="latency")]
    return plan, historical, candidate


def make_plan(cluster):
    return simd_plan(
        cluster, "native-ready-burst-c8d5fdd-r22", "c8d5fdd3c7c540eeff0d6da66361890e9b707ef2",
        "7c5dbb0ce055105b2cb299a65ac1ccb855f7e72ee0b29521083e4bbbcc979432", "ready-burst-native-mte",
        "1461ded30a974fd3acdbe285fa4f9d1d1747b6368bc670ae69efcfa59ee45ac9", 38811)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20, R21))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        compare(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
