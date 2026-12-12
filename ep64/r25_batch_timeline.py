"""Measure R25's metadata change at the two batch sizes that missed qualification."""
import argparse
import json
import os
from pathlib import Path

from native_return_dest import previous_winner
from native_saved_tail import BASE, read
from qualified_expert_boundaries import R20, R25, TRIALS
from reduce_window import followup
from simd_bs64 import run_phase

BATCHES = [32, 128]
CORE_FIELDS = ("first_send_from_core_start", "last_submit_from_core_start",
               "last_submit_to_first_issue_AIV1", "last_submit_to_poll_end_AIV1",
               "first_issue_from_core_start_AIV0", "first_issue_from_core_start_AIV1",
               "issue_count_AIV0", "issue_count_AIV1", "scalar_drain_time")


def build_plan(screen, parent_screen):
    run, sha, label = R25
    assert (screen["run"], screen["candidate"], screen["base"]) == (run, sha, BASE)
    assert (parent_screen["run"], parent_screen["candidate"]) == R20[:2]
    assert screen["matched_bs64_windows"] and screen["check_before_timing"]
    matched, candidate, _ = screen["timer_routes"]
    parent, = screen["extra_timer_cases"]
    assert [c["label"] for c in (matched, parent, candidate)] == ["matched-native-mte", R20[2], label]
    assert all(c["route"] == "native-mte" for c in (matched, parent, candidate))
    original_parent, = (c for c in parent_screen["comparison"] if c["label"] == R20[2])
    assert all(parent[k] == original_parent[k] for k in ("kernel_sha256", "checkout"))
    cases = [dict(c, kind="latency", bs=BATCHES) for c in (parent, candidate)]
    cases.extend(dict(c, kind="timer", bs=BATCHES) for c in (matched, parent, candidate))
    plan = followup(screen, "bs32-bs128-mte-timeline", cases, 39021)
    plan["core_window_batches"] = BATCHES
    return plan


def compact(state):
    assert state["candidate"] == R25[1] and state["base"] == BASE and state["stage"] == "complete"
    expected = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=BATCHES, routing="balanced")
    labels = (R20[2], R25[2])
    assert all(state["correctness"][label] == expected for label in labels)
    result = dict(run=R25[0] + "-bs32-bs128-mte-timeline", candidate=R25[1], parent=R20[1],
                  correctness=expected, latency_us={}, timer={})
    for label in labels:
        result["latency_us"][label] = {str(b): state["latency_us"][label][str(b)] for b in BATCHES}
    for label in ("matched-native-mte", *labels):
        result["timer"][label] = {}
        for b in BATCHES:
            row = state["timer"][label][str(b)]
            fleet = row["fleet"]
            assert row["timer_protocol"] == 11 and fleet["byte_count_source"] == "expert_recv_count"
            assert fleet["payload_rows"] == fleet["mte_rows"] == 64 * b * 6
            windows = row["core_windows"]
            result["timer"][label][b] = dict(fleet=fleet, cores={k: windows[k] for k in CORE_FIELDS if k in windows})
    for b in BATCHES:
        assert len({rows[b]["fleet"]["nonself_payload_bytes"] for rows in result["timer"].values()}) == 1
    return result


def main(directory):
    tasks = directory.parents[2]
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    assert read(tasks / "ep64-qualified-expert-boundaries" / "1" / "execution" / "execution.json")["status"] == "EXITED"
    winner = previous_winner(runs, TRIALS)
    if winner:
        print(json.dumps(dict(stage="qualified-candidate-available", candidate=winner["candidate"])))
        return

    def manifest(trial):
        run = trial[0]
        return read(tasks / ("ep64-" + run) / "1" / "execution" / (run + ".json"))

    plan = build_plan(manifest(R25), manifest(R20))
    saved = runs / plan["run"] / "state.json"
    state = read(saved) if saved.exists() else run_phase(plan, directory)
    report = json.dumps(compact(state), separators=(",", ":"), allow_nan=False)
    assert len(report.encode("utf-8")) < 24000
    print(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
