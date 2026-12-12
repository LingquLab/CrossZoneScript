"""Measure AIV1 metadata outside the live MTE send and final reduce buffers."""
import argparse
import json
import os
from pathlib import Path

from native_async_drain import compare, make_plan as drain_plan, matched_plan
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner
from r20_baseline_pair import R18, R19, R20, R21, R22, R23, R24

RUN = "native-tail-meta-f27bc92-r25"
CANDIDATE = "f27bc9232fb9c3ca1c62953d6522cc773bb3dcca"
PREVIOUS = "ep64-r20-recover-baseline-and-pair"


def make_plan(cluster):
    plan, historical, candidate = matched_plan(
        cluster, RUN, CANDIDATE,
        "0fc5628587576fd9e4248cd26c6f9cfd80f7f65e143ee55f5382479e0acb40cc", "tail-meta-native-mte",
        "50c65181b02e96383b692af171383b7006b64ce1d2bc9f016353d90dc4300f4f", 38931)
    parent_plan, _, parent = drain_plan(cluster)
    digest = parent["kernel_sha256"]
    plan["simd_headers"][digest] = parent_plan["simd_headers"][digest]
    parent = dict(parent, cache="/tmp/dg-" + RUN + "/jit-r20")
    urma = plan["timer_routes"][-1]
    plan["comparison"] = [dict(c, kind="latency") for c in (historical, candidate)]
    plan["diagnostic_latency"] = [dict(c, kind="latency", bs=[64]) for c in (parent, urma)]
    plan["extra_timer_cases"] = [dict(parent, kind="timer", bs=[64])]
    return plan, historical, candidate


def main(directory):
    wait_for_previous(directory, "ep64-" + R24[0])
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20, R21, R22, R23, R24))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
        return
    source = directory.parents[2] / ("ep64-" + R20[0]) / "1" / "execution" / (R20[0] + ".json")
    cluster = json.loads(source.read_text(encoding="utf-8-sig"))
    assert cluster["run"] == R20[0] and cluster["candidate"] == R20[1]
    compare(cluster, directory, make_plan, PREVIOUS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
