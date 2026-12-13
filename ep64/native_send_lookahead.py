"""Screen native MTE lookahead against URMA and measure work in the row gaps."""
import argparse
import contextlib
import json
import os
import shlex
import sys
from pathlib import Path

import send_row_intervals
from native_async_drain import compare, matched_plan
from native_early_stage import RUN as R26_RUN, CANDIDATE as R26_SHA
from native_saved_tail import BASE, read
from reduce_stage_pairs import read_node

RUN = "native-send-lookahead-5399f93-r28"
SHA = "5399f93694431c2b99134da0d16833573684810f"
CONTROL_SHA = "3aff1e2bcb53487b63992089ef0a664554829345"
LABEL = "lookahead-native-mte"
CONTROL = "probe-first-native-mte"
PREVIOUS = "ep64-r25-r26-recover-parent-tails"


def make_plan(cluster):
    plan, historical, candidate = matched_plan(
        cluster, RUN, SHA, "aed73afd25962bea88866c681bbba2a8baaf6f8cd0ee62feeb86be96497af247", LABEL,
        "d2eb37d1c3bc27176f6e93a21aef2f6e0e36b72c755830f589eb3e3e9165cad7", 39051)
    control = dict(candidate, label=CONTROL, checkout="/tmp/dg-" + RUN + "-simd-parent-src",
                   cache="/tmp/dg-" + RUN + "/jit-probe-first",
                   kernel_sha256="b62eccd696bcfeeb9fa4e8529a0fb2cc6677ba8809cb1108fda7016b44be6dcf")
    plan["simd_headers"][control["kernel_sha256"]] = plan["simd_headers"][candidate["kernel_sha256"]]
    plan["simd_parent_build"] = dict(revision=CONTROL_SHA, archive_sha256="4e6a96c694450a42b361d9ac985706baf821d79262847b0b0a2d417b79a87610")
    plan["extra_timer_cases"] = [dict(control, kind="timer", bs=[64])]
    plan["diagnostic_latency"] = [dict(control, kind="latency", bs=[64])]
    return plan, historical, candidate


def collect_gaps(plan, manifest):
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    assert resume.cfg["run"] == plan["run"] == RUN + "-timers"
    assert resume.candidate == SHA and resume.base == BASE
    folders = {tag: resume.run_output + "/timer-" + tag for tag in (CONTROL, LABEL)}
    script = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
    nodes = []
    resume.client = None
    try:
        for node in range(8):
            command = shlex.join([plan["python"], "-c", script, str(node), json.dumps(folders)])
            row, = read_node(resume, node, command)
            nodes.append(row)
    finally:
        if resume.client is not None:
            resume.client.close()
    return {tag: send_row_intervals.summarize(nodes, tag, tag == LABEL) for tag in folders}


def main(directory):
    original = directory.parents[2] / ("ep64-" + R26_RUN) / "1" / "execution"
    cluster = read(original / (R26_RUN + ".json"))
    assert (cluster["run"], cluster["candidate"], cluster["base"]) == (R26_RUN, R26_SHA, BASE)
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    with (directory / "benchmark-summary.log").open("w", encoding="utf-8") as log, contextlib.redirect_stdout(log):
        compare(cluster, directory, make_plan, PREVIOUS)
    first = read(root / RUN / "state.json")
    latency = dict(first.get("latency_us", {}))
    retry = root / (RUN + "-clock-retry") / "state.json"
    correctness = dict(first["correctness"])
    if retry.is_file():
        recovered = read(retry)
        assert recovered["stage"] == "complete" and recovered["candidate"] == SHA
        latency.update(recovered["latency_us"])
        correctness.update(recovered["correctness"])
    timer_run = RUN + "-timers"
    state = read(root / timer_run / "state.json")
    assert state["stage"] == "complete" and state["candidate"] == SHA
    manifest = directory / (timer_run + ".json")
    plan = read(manifest)
    latency.update(state["latency_us"])
    correctness.update(state["correctness"])
    reference = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")
    assert all(correctness[tag] == reference for tag in (CONTROL, LABEL, "upstream-v0"))
    times = {tag: latency[tag]["64"] for tag in (CONTROL, LABEL, "upstream-v0")}
    result = dict(run=RUN, candidate=SHA, direct_parent=CONTROL_SHA, urma=BASE,
                  timer0_bs64_us=times, correctness=reference,
                  gain_vs_urma_us={tag: round(times["upstream-v0"]["p50"]-times[tag]["p50"], 3)
                                   for tag in (CONTROL, LABEL)})
    result["timer1_bs64"] = {}
    for tag in times:
        data = state["timer"][tag]["64"]
        assert data["timer_protocol"] == 11
        fleet = data["fleet"]
        assert fleet["nonself_payload_bytes"] == 247726080
        result["timer1_bs64"][tag] = {k: fleet[k] for k in ("first_send_to_kernel_end_us", "nonself_payload_GBs_per_rank")}
    for suffix in ("reverse", "outer", "skew", "urma-skew"):
        path = root / (RUN + "-" + suffix) / "state.json"
        if path.is_file():
            data = read(path)
            assert data["candidate"] == SHA and data["stage"] == "complete"
            result[suffix] = dict(latency_us=data["latency_us"], correctness=data["correctness"])
    print(json.dumps(result, separators=(",", ":")), flush=True)
    gaps = collect_gaps(plan, manifest)
    print(json.dumps(dict(run=RUN, bs64_sender=gaps), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent)
