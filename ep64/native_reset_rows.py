"""Screen full-bank reset coalescing and compare the receiver timeline with its SIMD parent."""
import argparse
import json
import os
from pathlib import Path

from native_async_drain import compare
from native_ready_burst import R18, R19, R20, R21, simd_plan
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner

R22 = ("native-ready-burst-c8d5fdd-r22", "c8d5fdd3c7c540eeff0d6da66361890e9b707ef2", "ready-burst-native-mte")
PREVIOUS = "ep64-" + R22[0]


def make_plan(cluster):
    plan, historical, candidate = simd_plan(
        cluster, "native-reset-rows-67b1af2-r23", "67b1af2593694075a6344981bab4d1ebbd57797d",
        "e4a79a48fd8e53e9f0bd80ef8ced6970bd2566a55ed6af74467e61eaefee19ba", "reset-rows-native-mte",
        "106d4b41c0f8099bbf39b9ef70c6968ee42990b128df5c35132e868bdb6d4656", 38831)
    add_simd_parent(plan)
    return plan, historical, candidate


def add_simd_parent(plan):
    folder = "/tmp/dg-" + plan["run"]
    simd = plan["diagnostic_latency"][0]
    header = "b41d72d221ad4478741a2a1c8755dd8fe1b02508c3c6e5cb0523f1ea64ab6ae3"
    plan["simd_parent_build"] = dict(revision="d2fdcebf1bab01e107a2677b17ab041c686af690",
                                     archive_sha256="f89a6428a5411f06aaea88509f59dcd2eff1ef29c0192cd2080316abf123cedf")
    plan["simd_headers"][header] = plan["simd_headers"][simd["kernel_sha256"]]
    plan["scheduler_headers"][header] = plan["scheduler_headers"][simd["kernel_sha256"]]
    plan["extra_timer_cases"] = [dict(simd, label="matched-full-route-native-mte", kind="timer", bs=[64],
                                      kernel_sha256=header, checkout=folder + "-simd-parent-src", cache=folder + "/jit-r17-timer")]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20, R21, R22))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        compare(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
