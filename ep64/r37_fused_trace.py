"""Collect a timer-only R37 trace independently of the DeepEP reference communicator."""
import argparse
import json
import os
import sys
from pathlib import Path, PurePosixPath

import native_submit_stages as stages
import r37_shm_retry as previous
from native_receive_owners import wait_for_previous
from native_saved_tail import read
from r37_worker_evidence import error_details
from reduce_window import followup


def trace_plan(old):
    assert (old["run"], old["candidate"], old["base"]) == (previous.RUN, stages.SHA, stages.tail.BASE)
    case, = old["comparison"]
    assert (case["kind"], case["label"], case["route"], case["bs"], case["kernel_sha256"]) == (
        "timer", stages.LABEL, "native-mte", [128], stages.HEADER)
    paths = old["worker_paths"]["1"]
    scratch = PurePosixPath(paths["output"]).parent
    assert scratch.parent == PurePosixPath("/dev/shm") and scratch.name.startswith("dg-r37-")
    assert paths["checkouts"][stages.LABEL] == str(scratch / "src")
    plan = followup(old, "fused-trace", [case], 39477)
    plan.update(built_stage="failed:comparison", after_terminal=["failed:comparison"], check_during_timer=False,
                worker_paths={"1": dict(paths, output=str(scratch / "fused-trace-output"))})
    return plan


def collect(directory):
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs"
    tasks = directory.parents[2]
    previous_execution = tasks / "ep64-r37-node1-shm-retry" / "1/execution"
    assert read(previous_execution / "execution.json")["status"] == "EXITED"
    plan = trace_plan(read(previous_execution / (previous.RUN + ".json")))
    tag = "timer-" + stages.LABEL
    earlier = read(root / previous.RUN / "state.json")
    assert (earlier["stage"], earlier["candidate"], earlier["base"]) == ("failed:comparison", stages.SHA, stages.tail.BASE)
    assert not earlier["timer"] and not earlier["correctness"]
    cause = error_details(root / previous.RUN / (tag + "-1.log"))
    assert any("HCOMM_CHANNEL_STATUS_FAILED_INTERNAL" in m for m in cause["messages"])
    wait_for_previous(directory, "ep64-split-pair-bs64-bs128-after-r37-shm", seconds=86400)
    job = root / plan["run"]
    if (job / "state.json").exists():
        raise RuntimeError("Fused trace run already has benchmark state")
    state = stages.tail.measure(directory, plan)
    report = dict(run=plan["run"], candidate=stages.SHA, parent=stages.tail.NATIVE, batch=128,
                  stage=state["stage"], reference_check="not_run", timer=1, clock_align=1)
    assert not state["correctness"] and not state["latency_us"]
    if state["stage"] != "complete":
        report["workers"] = {w["node"]: dict(rc=w["rc"], **error_details(job / (tag + "-" + str(w["node"]) + ".log")))
                             for w in state["failures"]["failed:"+tag]}
        (job / "fused-trace-failure.json").write_text(json.dumps(report), encoding="utf-8")
        for worker in report["workers"].values():
            worker.pop("frames", None)
            worker["messages"] = worker["messages"][-1:] if "messages" in worker else []
        print(json.dumps(report, separators=(",", ":")), file=sys.stderr)
        return 1
    fleet = state["timer"][stages.LABEL]["128"]["fleet"]
    assert fleet["mte_rows"] == fleet["payload_rows"] == 49152 and fleet["nonself_payload_bytes"] == 495452160
    report["first_send_to_kernel_end_us"] = fleet["first_send_to_kernel_end_us"]
    report["final_block"] = stages.analyze(directory, plan)
    assert report["final_block"]["rows_checked"] == 8192
    import resume
    (job / "final-block-stages.json").write_text(json.dumps(report), encoding="utf-8")
    report["node1_archive_bytes"] = previous.save_node1_trace(resume, job)
    print(json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    raise SystemExit(collect(parser.parse_args().args_file.parent))
