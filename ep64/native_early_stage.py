"""Time the AIV1 reduce-stage handoff with the original MTE push ring."""
import argparse
import json
import os
from pathlib import Path

from native_async_drain import compare, matched_plan
from native_tail_meta import CANDIDATE as TAIL_SHA, RUN as TAIL_RUN, make_plan as tail_plan
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner
from r20_baseline_pair import R18, R19, R20, R21, R22, R23, R24

RUN = "native-early-stage-4738cfa-r26"
CANDIDATE = "4738cfa17ed491f9577eeedec69b046df12affc5"
PREVIOUS = "ep64-" + TAIL_RUN


def make_plan(cluster):
    plan, historical, candidate = matched_plan(
        cluster, RUN, CANDIDATE,
        "31a2c7ae9d1969c0ba2c7d757c8a59a0623a12336afb001b6c0e6b128550f9b2", "early-stage-native-mte",
        "2251634d41941ae54a9b14282a93814624374cdf7c6a57f86c3ff45c7a4af857", 38961)
    parent_plan, _, parent = tail_plan(cluster)
    prefix = "/tmp/dg-" + RUN
    parent = dict(parent, checkout=prefix + "-simd-parent-src", cache=prefix + "/jit-tail-meta")
    plan["simd_parent_build"] = dict(revision=TAIL_SHA, archive_sha256=parent_plan["candidate_archive_sha256"])
    digest = parent["kernel_sha256"]
    plan["simd_headers"][digest] = parent_plan["simd_headers"][digest]
    plan["comparison"] = [dict(c, kind="latency") for c in (historical, candidate)]
    plan["diagnostic_latency"] = [dict(c, kind="latency", bs=[64]) for c in (parent, plan["timer_routes"][-1])]
    plan["extra_timer_cases"] = [dict(parent, kind="timer", bs=[64])]
    return plan, historical, candidate


def main(directory):
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18, R19, R20, R21, R22, R23, R24, (TAIL_RUN, TAIL_SHA, "tail-meta-native-mte")))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
        return
    source = directory.parents[2] / ("ep64-" + R20[0]) / "1" / "execution" / (R20[0] + ".json")
    cluster = json.loads(source.read_text(encoding="utf-8-sig"))
    assert (cluster["run"], cluster["candidate"]) == R20[:2]
    compare(cluster, directory, make_plan, PREVIOUS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
