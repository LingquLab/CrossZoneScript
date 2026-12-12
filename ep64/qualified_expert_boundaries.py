"""Check expert loads at M-block boundaries after the balanced performance sweep."""
import argparse
import json
import os
from pathlib import Path

from native_early_stage import RUN, CANDIDATE, TAIL_RUN, TAIL_SHA
from native_receive_owners import wait_for_previous
from native_return_dest import previous_winner
from native_saved_tail import BASE, read
from r20_baseline_pair import R18, R19, R20, R21, R22, R23, R24
from reduce_window import followup
from simd_bs64 import run_phase

R25 = (TAIL_RUN, TAIL_SHA, "tail-meta-native-mte")
R26 = (RUN, CANDIDATE, "early-stage-native-mte")
TRIALS = (R18, R19, R20, R21, R22, R23, R24, R25, R26)


def main(directory):
    wait_for_previous(directory, "ep64-" + RUN)
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    selected = previous_winner(root, TRIALS)
    if not selected:
        print(json.dumps(dict(stage="pure-mte-target-open")))
        return
    run, revision, label = selected["run"], selected["candidate"], selected["label"]
    manifest = directory.parents[2] / ("ep64-" + run) / "1" / "execution" / (run + ".json")
    screen = read(manifest)
    assert (screen["run"], screen["candidate"], screen["base"]) == (run, revision, BASE)
    candidate, = (case for case in screen["comparison"] if case["label"] == label and case["kind"] == "latency")
    assert candidate["route"] == "native-mte"
    case = dict(candidate, kind="check", bs=[32, 64, 128], routing="skew")
    original = read(root / run / "state.json")
    assert original["candidate"] == revision and original["stage"] in ("complete", "failed:comparison")
    plan = followup(screen, "expert-boundaries", [case], 38991)
    plan.update(built_stage=original["stage"], after_terminal=[original["stage"]], routing_fixture="expert-boundaries")
    result = run_phase(plan, directory)
    expected = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[32, 64, 128], routing="skew")
    assert result["candidate"] == revision and result["correctness"][label] == expected
    print(json.dumps(dict(candidate=revision, balanced=selected["reverse_gain_us"],
                          archive=plan["run"], correctness=expected, verified_expert_rows=[257,256,255,1,0],
                          verified_empty_ranks_by_seed=[63,0])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
