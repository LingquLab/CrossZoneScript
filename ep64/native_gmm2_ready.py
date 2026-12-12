"""Measure the cost of polling one GMM2-ready counter on native MTE."""
import argparse
import json
import os
from pathlib import Path

from native_receive_owners import run, wait_for_previous
from native_return_dest import previous_winner
from reduce_window import make_screen

PREVIOUS = "ep64-native-return-dest-d806adc-r18"
R18 = ("native-return-dest-d806adc-r18", "d806adce94a38669486fb8f1a5ab38c7f14caab1", "cached-dest-native-mte")


def make_plan(cluster):
    screen, historical, _ = make_screen(cluster)
    name = "native-gmm2-ready-0cef484-r19"
    folder = "/tmp/dg-" + name
    header = "f88f1f8de67fc0fd939586ee912922eaba35583073604986f0d3fc5feee70090"
    candidate = dict(label="single-ready-native-mte", route="native-mte", checkout=folder + "-src",
                     cache=folder + "/jit-single-ready", kernel_sha256=header)
    screen["simd_headers"][header] = screen["simd_headers"][historical["kernel_sha256"]]
    screen.update(after_run="routed-prefetch-2fa2c1b-r15", source_revision="2fa2c1b38941cded26d589e70e9c99dbd0374fb7",
                  run=name, source_dir=name + "-src", candidate="0cef484e2a2dd6867d6ff36869fba0203ed8915e",
                  candidate_archive_sha256="45214f0f870c1288aa0cd38b335165c7c416e63a47c181ba6448cfe260c86904",
                  comparison=[dict(case, kind="latency") for case in (historical, candidate)], master_port=38737)
    return screen, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    directory = args.args_file.parent
    wait_for_previous(directory, PREVIOUS)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    winner = previous_winner(runs, (R18,))
    if winner:
        print(json.dumps(dict(stage="pure-mte-target-already-met", prior_trial=winner)))
    else:
        run(json.loads(args.args_file.read_text(encoding="utf-8-sig")), directory, make_plan, PREVIOUS)
