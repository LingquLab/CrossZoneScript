"""Test moving the first routed read into the shared GMM2 wait on the R14 fleet."""
import argparse
import json
import time
from pathlib import Path

from reduce_window import compare, make_screen


def make_prefetch_plan(cluster):
    plan, historical, parent = make_screen(cluster)
    prior_run = plan["run"]
    run = "routed-prefetch-2fa2c1b-r15"
    folder = "/tmp/dg-" + run
    header = "41f13d36053e84cfeb2af58f9e81bce9edf03643813304951a5a953d0da660eb"
    candidate = dict(label="prefetch-mte100", route=100, checkout=folder + "-src",
                     cache=folder + "/jit-prefetch", kernel_sha256=header)
    plan.update(run=run, source_dir=run + "-src", after_run=prior_run,
                after_terminal=["complete", "failed:comparison"], source_revision=plan["candidate"],
                candidate="2fa2c1b38941cded26d589e70e9c99dbd0374fb7",
                candidate_archive_sha256="827b23356fbcfd28a2ab6075e8a4b4ffa7ff72f10b4ea467e0940e91cf2f4389",
                master_port=38681)
    plan["simd_headers"][header] = plan["simd_headers"][parent["kernel_sha256"]]
    plan["comparison"] = [dict(case, kind="latency") for case in (historical, candidate, parent)]
    plan["comparison"] += [dict(case, kind="timer") for case in (candidate, parent)]
    return plan, historical, candidate


def wait_for_r14(directory):
    runs = directory.parents[2]
    receipt = runs / "ep64-window-f0a8767-r14" / "1" / "execution" / "execution.json"
    deadline = time.monotonic() + 18000
    while True:
        status = json.loads(receipt.read_text(encoding="utf-8-sig"))["status"]
        if status == "EXITED":
            return
        if status not in {"STARTING", "RUNNING"} or time.monotonic() >= deadline:
            raise RuntimeError(f"R14 fleet handoff unresolved ({status})")
        time.sleep(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    plan, historical, candidate = make_prefetch_plan(json.loads(args.args_file.read_text(encoding="utf-8-sig")))
    # R14 may run an opposite-order pair after its main state already says "complete".
    wait_for_r14(args.args_file.parent)
    compare(plan, historical, candidate, args.args_file.parent)
