"""Compare the cost of polling GMM2 readiness before the local FIX credit is returned."""
import argparse
import json
import os
from pathlib import Path

from native_async_drain import compare, matched_plan
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner
from pure_vs_urma import R18, R19

PREVIOUS = "ep64-native-async-drain-079d38a-r20"
R20 = ("native-async-drain-079d38a-r20", "079d38aae102a6990cb10bfcaa587dc592035670", "async-drain-native-mte")


def make_plan(cluster):
    plan, historical, candidate = matched_plan(
        cluster, "native-local-ready-ab6b542-r21", "ab6b542b8d75f85da1e05fc686bc7f65af601f77",
        "397447d8d3079071aec8ad1df52182bc222c2be9e3bec9a1e9791af1a7cc9cd5", "local-ready-native-mte",
        "33e55c63db17d7a359b7aaa667ef8cdbacddc7994d61ed6d440cb445291ba843", 38791)
    parent_scheduler = "5e71477f3d1ac2c93df6dab99742e3ee946765492f1a185d558f108071fb7ba7"
    plan["scheduler_headers"] = {case["kernel_sha256"]: parent_scheduler for case in plan["comparison"]}
    plan["scheduler_headers"][candidate["kernel_sha256"]] = "293be80d6b1b3d56a4c5bb7e29123317d1ef236e24d7e7f2e1c1b94400176e3e"
    # Keep a failed V0 calibration from discarding a valid pure-MTE pair.
    plan["diagnostic_latency"] = [case for case in plan["comparison"] if case["route"] is None]
    plan["comparison"] = [case for case in plan["comparison"] if case["route"] is not None]
    return plan, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        compare(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
