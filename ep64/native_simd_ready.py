"""Measure six-route SIMD reduction with the single GMM2-ready counter."""
import argparse
import json
import os
from pathlib import Path

from native_async_drain import compare
from native_gmm2_ready import make_plan as single_ready_plan
from native_ready_burst import R18, R19, R20, R21, simd_plan
from native_receive_owners import wait_for_previous
from native_reset_rows import R22, add_simd_parent
from native_return_dest import previous_winner

R23 = ("native-reset-rows-67b1af2-r23", "67b1af2593694075a6344981bab4d1ebbd57797d", "reset-rows-native-mte")
PREVIOUS = "ep64-" + R23[0]


def make_plan(cluster):
    plan, historical, candidate = simd_plan(
        cluster, "native-simd-ready-9e2ed69-r24", "9e2ed698ab34c900d7e9d74091b97c0afed0331e",
        "bb49b843f06fcdeefa5efc80d22620ff942413e88f56b9251257bd2d56d5bd79", "simd-ready-native-mte",
        "0793e8b587ba79c4b3c48cf61f1ff6a5ae68b2f8d4ffd7853e8154583250e17f", 38851)
    add_simd_parent(plan)
    single_plan, _, single = single_ready_plan(cluster)
    single = dict(single, kind="latency", cache="/tmp/dg-" + plan["run"] + "/jit-r19")
    plan["diagnostic_latency"].insert(1, single)
    header = single["kernel_sha256"]
    plan["simd_headers"][header] = single_plan["simd_headers"][header]
    plan["scheduler_headers"][header] = plan["scheduler_headers"][historical["kernel_sha256"]]
    original = ["77a742941e9002dce51c2fa33b17a36a89225b0821691d9311e092375155f3b3",
                "76a5ccb8bf1d54463f5a630d0b3fc73aeb0c23dbbfce68fe564773e99bcc552f"]
    single_counter = ["d27a211c1236a08657bd0a42e41012b8e10ba7a53af98c7912171f72531940e2",
                      "30638bd38bec7a78ce8ca71df5751dd3a0abc064dd70d8268e968e67db923580"]
    plan["progress_headers"] = dict.fromkeys(plan["scheduler_headers"], original)
    for case in (candidate, single):
        plan["progress_headers"][case["kernel_sha256"]] = single_counter
    return plan, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20, R21, R22, R23))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        compare(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
