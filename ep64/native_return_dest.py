"""Screen cached native MTE write destinations after the two receive-side trials."""
import argparse
import json
import os
from pathlib import Path

from native_receive_owners import run, wait_for_previous
from native_pair_status import BASE, snapshot
from reduce_window import gain, make_screen

PREVIOUS = "ep64-native-full-route-06e781f-r17"


def make_plan(cluster):
    screen, historical, _ = make_screen(cluster)
    name = "native-return-dest-d806adc-r18"
    folder = "/tmp/dg-" + name
    header = "bb497ab53183406a3b437152a6cc821a88620696087709790d80c6ef2bba37ec"
    candidate = dict(label="cached-dest-native-mte", route="native-mte", checkout=folder + "-src",
                     cache=folder + "/jit-return-dest", kernel_sha256=header)
    screen["simd_headers"][header] = screen["simd_headers"][historical["kernel_sha256"]]
    screen.update(after_run="routed-prefetch-2fa2c1b-r15", source_revision="2fa2c1b38941cded26d589e70e9c99dbd0374fb7",
                  run=name, source_dir=name + "-src", candidate="d806adce94a38669486fb8f1a5ab38c7f14caab1",
                  candidate_archive_sha256="8bb3ece4ecd61d3e7fb58dbd2beb916a5d17e35a3e3f1ceba6ca57abb15e6ea6",
                  comparison=[dict(case, kind="latency") for case in (historical, candidate)], master_port=38721)
    return screen, historical, candidate


def previous_winner(runs, extra_trials=()):
    trials = (
        ("native-aiv0-a4046f5-r16", "a4046f56ed0f655555843d243a0d0634b031f1e4", "aiv0-native-mte"),
        ("native-full-route-06e781f-r17", "06e781f9849b04db13cb13a0935755d0f5f53b54", "full-route-native-mte"),
    )
    for name, commit, label in trials + extra_trials:
        skew_file = runs / (name + "-skew") / "state.json"
        if not skew_file.is_file():
            continue
        skew = json.loads(skew_file.read_text(encoding="utf-8-sig"))
        check = skew.get("correctness", {}).get(label, {})
        if skew["candidate"] != commit or skew["stage"] != "complete" or check.get("routing") != "skew":
            continue
        if check.get("ranks") != 64 or sorted(check.get("bs", [])) != [32, 64, 128]:
            continue
        reverse = json.loads((runs / (name + "-reverse") / "state.json").read_text(encoding="utf-8-sig"))
        outer = json.loads((runs / (name + "-outer") / "state.json").read_text(encoding="utf-8-sig"))
        assert all(s["candidate"] == commit and s["stage"] == "complete" for s in (reverse, outer))
        if any(s.get("base") != BASE or "upstream-v0" not in s["latency_us"] for s in (reverse, outer)):
            continue
        screen_gain = snapshot(runs, name, commit, label).get("gain_vs_urma_us")
        if screen_gain is None or screen_gain["p50"] < 2:
            continue
        gains = [gain(s, label, "upstream-v0") for s in (reverse, outer)]
        if set(gains[0]) == {"32", "64", "128"} and set(gains[1]) == {"32", "128"} and all(min(g.values()) >= 2 for g in gains):
            return dict(run=name, label=label, candidate=commit, baseline="upstream-v0", baseline_revision=BASE,
                        reverse_gain_us=gains[0], outer_gain_us=gains[1], skew=check)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    winner = previous_winner(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs")
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        run(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
