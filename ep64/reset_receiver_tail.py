"""Inspect the BS64 receiver finish times in the saved R23 parent/candidate pair."""
import argparse
import json
import os
import shlex
import sys
from pathlib import Path

from native_receive_owners import wait_for_previous
from native_saved_tail import BASE, distribution, read
from native_simd_ready import R23

RUN, REVISION, CANDIDATE = R23
PARENT = "matched-full-route-native-mte"
LANES = ("AIV_FINAL_REDUCE_POLL-AIV0", "AIV_FINAL_REDUCE_POLL-AIV1")


def lane_summary(ranks, fleet):
    assert set(ranks) == set(range(64))
    assert {v["timer_protocol"] for v in ranks.values()} == {11}
    assert len({v["aligned"]["reference"] for v in ranks.values()}) == 1
    assert sum(v["rows"].get("AIV_COMBINE_BLOCK", 0) for v in ranks.values()) == fleet["mte_rows"]
    sends = [v["aligned"]["first_send"] for v in ranks.values() if v["aligned"]["first_send"] is not None]
    origin = min(sends)
    ends = {r: [v["aligned"]["last"][lane] for lane in LANES] for r, v in ranks.items()}
    differences = [b - a for a, b in ends.values()]
    summary = {"rank_gap_aiv1_minus_aiv0": distribution(differences),
               "ranks_by_last_reduce_lane": {"AIV0": sum(x < 0 for x in differences),
                                             "AIV1": sum(x > 0 for x in differences), "tie": differences.count(0)}}
    for i, lane in enumerate(LANES):
        end = max(pair[i] for pair in ends.values())
        relative = round((end-origin)/1000, 3)
        assert relative == fleet["last_end_us_from_first_send"][lane]
        summary[lane] = dict(end_from_first_send_us=relative, ranks=[r for r, pair in ends.items() if pair[i] == end])
    last_reduce = max(max(pair) for pair in ends.values())
    kernel_end = max(v["aligned"]["kernel_end"] for v in ranks.values())
    assert kernel_end >= last_reduce
    summary["fleet_reduce_end_to_kernel_end_us"] = round((kernel_end-last_reduce)/1000,3)
    return summary, {r: [t-origin for t in pair] for r, pair in ends.items()}


def main(directory):
    task = "ep64-" + RUN
    wait_for_previous(directory, task)
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    execution = directory.parents[2] / task / "1" / "execution"
    report = dict(candidate=REVISION, bs=64, phases={}, latency_us={})
    labels = (PARENT, CANDIDATE)
    for suffix in ("", "-clock-retry", "-timers", "-trace-recovery"):
        name = RUN + suffix
        path = runs / name / "state.json"
        if not path.is_file():
            continue
        state = read(path)
        assert (state["candidate"], state["base"]) == (REVISION, BASE)
        report["phases"][name] = dict(stage=state["stage"], failed=list(state.get("failures", {})))
        for tag, sizes in state.get("latency_us", {}).items():
            if "64" in sizes:
                assert state["correctness"][tag] == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")
                report["latency_us"][tag] = sizes["64"]
        if not all("64" in state.get("timer", {}).get(tag, {}) for tag in labels):
            continue
        manifest = execution / (name + ".json")
        plan = read(manifest)
        assert (plan["run"], plan["candidate"], plan["matched_bs64_windows"]) == (name, REVISION, True)
        assert plan["simd_parent_build"]["revision"] == "d2fdcebf1bab01e107a2677b17ab041c686af690"
        sys.argv = [sys.argv[0], "--args-file", str(manifest)]
        import resume
        paired = []
        report["receiver_tails"] = {}
        resume.client = resume.connect()
        try:
            for tag in labels:
                folder = resume.run_output + "/timer-" + tag
                def collect(node):
                    command = shlex.join([plan["python"], "-c", resume.COLLECT, folder, "timer", str(node), "64"])
                    rc, output = resume.run_node(node, resume.docker(command), 240)
                    if rc:
                        raise RuntimeError(f"R23 archived receiver trace unavailable on node {node}, rc={rc}")
                    ranks = json.loads(output.strip().splitlines()[-1])["64"]
                    assert set(map(int, ranks)) == set(range(node*8, node*8+8))
                    return ranks
                ranks = {int(r): v for node in resume.many(collect) for r, v in node.items()}
                summary, ends = lane_summary(ranks, state["timer"][tag]["64"]["fleet"])
                report["receiver_tails"][tag] = summary
                paired.append(ends)
        finally:
            resume.client.close()
        before, after = paired
        report["same_rank_end_delta_from_first_send"] = {
            lane: distribution([after[r][i] - before[r][i] for r in before]) for i, lane in enumerate(LANES)}
        break
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file.parent)
