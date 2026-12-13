"""Read the last native MTE sender on each rank from the completed R29 BS64 traces."""
import argparse
import json
import os
import shlex
import sys
from pathlib import Path

import send_row_intervals
from native_receive_owners import wait_for_previous
from native_saved_tail import BASE, distribution, read
from native_send_lookahead import CONTROL, CONTROL_SHA
from reduce_stage_pairs import read_node

RUN = "native-send-first-da7e1e8-r29"
SHA = "da7e1e8ad78908f09242f35bc53979d1fd8a12b0"
LABEL = "send-first-native-mte"


def summarize(ranks):
    assert set(ranks) == set(range(64))
    result = {}
    for tag in (CONTROL, LABEL):
        samples = [rank[tag]["latest"] for rank in ranks.values()]
        result[tag] = {key: distribution([row[key] for row in samples]) for key in samples[0]}
        cross = sum(row["cross_block_gap"] for row in samples)
        ready = sum(row["cross_gap_after_observed_ready"] for row in samples)
        assert 0 <= ready <= cross and cross > 0
        result[tag]["cross_gap_observed_ready_pct"] = round(100 * ready / cross, 2)
    result["same_last_sender_count"] = sum(r[CONTROL]["lane"] == r[LABEL]["lane"] for r in ranks.values())
    fields = ("rank_first_to_last_submit", "cross_block_gap", "cross_gap_after_observed_ready")
    for group in ("parent_lane", "latest"):
        result[group + "_candidate_minus_parent_us"] = {
            key: distribution([r[LABEL][group][key] - r[CONTROL]["latest"][key] for r in ranks.values()])
            for key in fields}
    return result


def main(directory):
    task = "ep64-" + RUN
    wait_for_previous(directory, task)
    timer_run = RUN + "-timers"
    manifest = directory.parents[2] / task / "1" / "execution" / (timer_run + ".json")
    state = read(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / timer_run / "state.json")
    assert (state["stage"], state["candidate"], state["base"]) == ("complete", SHA, BASE)
    cfg = read(manifest)
    assert (cfg["run"], cfg["candidate"], cfg["base"]) == (timer_run, SHA, BASE)
    assert cfg["simd_parent_build"]["revision"] == CONTROL_SHA
    for tag in (CONTROL, LABEL):
        data = state["timer"][tag]["64"]
        assert data["timer_protocol"] == 11 and data["fleet"]["mte_rows"] == 24576
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    folders = {tag: resume.run_output + "/timer-" + tag for tag in (CONTROL, LABEL)}
    script = Path(send_row_intervals.__file__).read_text(encoding="utf-8")
    resume.client = None
    ranks = {}
    try:
        for node in range(8):
            cmd = shlex.join([cfg["python"], "-c", script, str(node), json.dumps(folders), "--rank-tail"])
            part, = read_node(resume, node, cmd)
            assert set(map(int, part)) == set(range(8 * node, 8 * node + 8))
            ranks.update((int(rank), value) for rank, value in part.items())
    finally:
        if resume.client is not None:
            resume.client.close()
    print(json.dumps(dict(run=timer_run, bs=64, candidate=SHA, parent=CONTROL_SHA,
                          rank_last_sender=summarize(ranks)), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
