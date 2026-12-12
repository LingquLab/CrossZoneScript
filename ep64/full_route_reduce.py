"""Measure native SIMD full-route reduction against the historical pure MTE kernel."""
import argparse
import json
from pathlib import Path

from native_receive_owners import run
from reduce_window import make_screen


def make_plan(cluster):
    screen, historical, _ = make_screen(cluster)
    name = "native-full-route-06e781f-r17"
    folder = "/tmp/dg-" + name
    header = "0fb4ec2ea0da5846da44700b2e23bbc656d90c3e302d10c3a271a4e8008a4aab"
    candidate = dict(label="full-route-native-mte", route="native-mte", checkout=folder + "-src",
                     cache=folder + "/jit-full-route", kernel_sha256=header)
    screen["simd_headers"][header] = "4c9b657300db01eda348472f93b57ff67c89ec579d4db9c04b22575d2675f74b"
    screen.update(after_run="routed-prefetch-2fa2c1b-r15", source_revision="2fa2c1b38941cded26d589e70e9c99dbd0374fb7",
                  run=name, source_dir=name + "-src", candidate="06e781f9849b04db13cb13a0935755d0f5f53b54",
                  candidate_archive_sha256="3419906a855790068c85fb8c5cf0bee7d7718046e0e361640584a513808363ab",
                  comparison=[dict(case, kind="latency") for case in (historical, candidate)], master_port=38710)
    return screen, historical, candidate


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    run(json.loads(args.args_file.read_text(encoding="utf-8-sig")), args.args_file.parent,
        make_plan, "ep64-native-aiv0-a4046f5-r16")
