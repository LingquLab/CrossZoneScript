"""Capture the BS128 scalar issue stages after the R36 fleet run finishes."""
import argparse
import json
import os
import shlex
import sys
import time
from collections import Counter
from pathlib import Path

import native_rank_row_order as r36
import ready_tail_and_checkpoint as tail
import row_submit_stages as rows
from native_receive_owners import wait_for_previous
from native_saved_tail import distribution, read
from reduce_stage_pairs import read_node


SHA = "1d2a8c82347d15ecce0d27b45fd50cb014ae2990"
RUN = "native-submit-stages-1d2a8c8-r37"
LABEL = "native-row-stages"
HEADER = "d50fd65b35cfd1d9c504c58386ec07bc6c84dd28a19e8d2c9a2f78cbac16122a"
ARCHIVE = "99a4dc5e82b2c36a6719042d4266d528906911110c3ec8870388e542122a1e14"


def make_plan(old):
    assert (old["run"], old["candidate"], old["base"]) == (r36.RUN, r36.SHA, tail.BASE)
    parent, = (c for c in old["comparison"] if c["label"] == tail.N and c["kind"] == "latency")
    assert parent["route"] == "native-mte"
    source = RUN + "-src"
    case = dict(parent, label=LABEL, kind="timer", bs=[128], checkout="/tmp/dg-" + source,
                cache="/tmp/dg-" + RUN + "/jit-stages", kernel_sha256=HEADER)
    plan = dict(old, run=RUN, candidate=SHA, candidate_archive_sha256=ARCHIVE, source_dir=source,
                source_revision=r36.SHA, after_run=r36.RUN, reference_run=r36.RUN,
                after_terminal=["complete", "failed:comparison"], comparison=[case], master_port=39461,
                check_during_timer=True, matched_bs64_windows=False, bs=[128])
    for key in ("simd_headers", "scheduler_headers", "progress_headers"):
        if key in plan:
            plan[key] = {**plan[key], HEADER: plan[key][parent["kernel_sha256"]]}
    return plan


def recover_r36(root):
    result = {}
    for suffix, batch in (("", 128), ("-bs64", 64), ("-reverse-128", 128), ("-reverse-64", 64), ("-skew", 128)):
        path = root / (r36.RUN + suffix) / "state.json"
        if path.is_file():
            state = read(path)
            assert (state["candidate"], state["base"]) == (r36.SHA, tail.BASE)
            result[path.parent.name] = dict(tail.report(state, [batch]), reference=state["correctness"])
    return result


def watch_bs64(directory):
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    run = r36.RUN + "-bs64"
    watched = (tail.SPLIT, tail.ALL, tail.V0)
    deadline = time.monotonic() + 1800
    while True:
        phases = recover_r36(root)
        small = phases.get(run, {})
        latency = small.get("latency_us", {})
        failures = small.get("failed", [])
        if (all(k in latency or "failed:latency-" + k in failures for k in watched)
                or small.get("stage") in ("complete", "failed:comparison")
                or time.monotonic() >= deadline):
            break
        receipt = directory.parents[2] / ("ep64-" + r36.RUN) / "1/execution/execution.json"
        if receipt.is_file() and read(receipt)["status"] == "EXITED":
            break
        time.sleep(15)
    result = dict(urma=tail.BASE, fixed_split=r36.split.SHA, full_mte=tail.OLD_SHA,
                  r36=r36.SHA, phases=phases)
    path = root / RUN / "state.json"
    if path.is_file():
        state = read(path)
        assert (state["candidate"], state["base"]) == (SHA, tail.BASE)
        result["r37"] = dict(stage=state["stage"], failed=list(state.get("failures", {})),
                             timer_cases=list(state["timer"]))
    return result


def analyze(directory, plan):
    sys.argv = [sys.argv[0], "--args-file", str(directory / (plan["run"] + ".json"))]
    import resume
    program = Path(rows.__file__).read_text(encoding="utf-8")
    ranks = []
    resume.client = None
    try:
        for node in range(8):
            folder = resume.node_output(node) + "/timer-" + LABEL
            cmd = shlex.join(["nice", "-n", "19", plan["python"], "-c", program, str(node), folder])
            part, = read_node(resume, node, cmd)
            assert set(map(int, part)) == set(range(node * 8, node * 8 + 8))
            ranks.extend(part[str(i)] for i in range(node * 8, node * 8 + 8))
    finally:
        if resume.client is not None:
            resume.client.close()
    assert [r["rank"] for r in ranks] == list(range(64))
    def share(key):
        totals = {stage: sum(r[key][stage] for r in ranks) for stage in rows.STAGES}
        return {stage: round(100 * value / sum(totals.values()), 2) for stage, value in totals.items()}
    return dict(rows_checked=len(ranks)*32*4,
                rank_span=distribution([r["rank_span"] for r in ranks]),
                longest_submit=distribution([r["longest_submit"] for r in ranks]),
                slow_row_stages={s: distribution([r["longest_stages"][s] for r in ranks]) for s in rows.STAGES},
                slow_row_stage_cycle_pct=share("longest_stages"), all_rows_stage_cycle_pct=share("all_stages"),
                slow_row_position_counts=dict(Counter(r["position"] for r in ranks)))


def main(directory):
    task = "ep64-" + r36.RUN
    wait_for_previous(directory, task)
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    prior = directory.parents[2] / task / "1" / "execution" / (r36.RUN + ".json")
    plan = make_plan(read(prior))
    prior_results = recover_r36(root)
    print(json.dumps(dict(prior_candidate=r36.SHA, prior=prior_results), separators=(",", ":")), flush=True)
    state = tail.measure(directory, plan)
    if state["stage"] != "complete":
        from r33_failed_workers import sample_log
        details = {}
        for key, workers in state.get("failures", {}).items():
            details[key] = []
            for worker in workers:
                log = sample_log(root / RUN / (key.removeprefix("failed:") + "-" + str(worker["node"]) + ".log"))
                details[key].append(dict(node=worker["node"], rc=worker["rc"], phase=log.get("phase"),
                                         signals=log.get("signals", [])))
        print(json.dumps(dict(run=RUN, stage=state["stage"], failed=details)), file=sys.stderr)
        raise SystemExit(1)
    check = state["correctness"][LABEL]
    assert check == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[128], routing="balanced")
    fleet = state["timer"][LABEL]["128"]["fleet"]
    assert fleet["mte_rows"] == fleet["payload_rows"] == 64 * 128 * 6
    assert fleet["nonself_payload_bytes"] == 495452160
    print(json.dumps(dict(run=RUN, candidate=SHA, parent=tail.NATIVE, bs=128, reference=check,
                          first_send_to_kernel_end_us=fleet["first_send_to_kernel_end_us"],
                          final_block=analyze(directory, plan)), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args_file = parser.parse_args().args_file
    if read(args_file).get("watch_bs64") is True:
        print(json.dumps(watch_bs64(args_file.parent), separators=(",", ":")))
    else:
        main(args_file.parent)
