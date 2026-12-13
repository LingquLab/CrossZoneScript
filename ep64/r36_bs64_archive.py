"""Recover the BS64 split/URMA latency pair from the finished R36 forward phase."""
import argparse
import json
import os
import shlex
import sys
from pathlib import Path

from native_rank_row_order import RUN, SHA, split, tail
from native_saved_tail import read
from r16_saved_samples import INVENTORY
from r33_failed_workers import sample_log
from reduce_stage_pairs import read_node


def recover(directory):
    run = RUN + "-bs64"
    manifest = directory.parents[2] / ("ep64-" + RUN) / "1/execution" / (run + ".json")
    plan = read(manifest)
    archive = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs" / run
    state = read(archive / "state.json")
    assert (plan["run"], plan["candidate"], plan["aligned_split_revision"], plan["base"]) == (
        run, SHA, split.SHA, tail.BASE)
    assert (state["candidate"], state["base"], state["stage"]) == (SHA, tail.BASE, "failed:comparison")
    cases = {c["label"]: c for c in plan["comparison"] if c["kind"] == "latency"}
    assert plan["bs"] == [64] and plan["check_before_timing"]
    assert cases[tail.SPLIT]["kernel_sha256"] == split.HEADER and plan["last_block_mte_percent"][tail.SPLIT] == 50
    assert plan["last_block_mte_percent"][tail.V0] == 0
    report = dict(run=run, urma=tail.BASE, split=split.SHA, full_mte=tail.OLD_SHA, failed_workers={},
                  rank_files={}, archive_latency_us={}, recorded=tail.report(state, [64]))
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    resume.client = None
    try:
        for label in (tail.SPLIT, tail.V0):
            tag = "latency-" + label
            workers = state["failures"]["failed:" + tag]
            groups = {}
            for worker in workers:
                node = worker["node"]
                log = sample_log(archive / f"{tag}-{node}.log")
                key = json.dumps(dict(rc=worker["rc"], phase=log.get("phase", {}), cases=log.get("cases", []),
                                      signals=log.get("signals", []), diagnostics=log.get("diagnostics", [])),
                                 sort_keys=True)
                groups.setdefault(key, []).append(node)
            report["failed_workers"][label] = [dict(nodes=nodes, **json.loads(key)) for key, nodes in groups.items()]

            folder = resume.run_output + "/" + tag
            def inspect(node, program, args):
                cmd = shlex.join(["nice", "-n", "19", plan["python"], "-c", program, *args])
                result, = read_node(resume, node, cmd)
                return result
            files = [inspect(node, INVENTORY, [folder, str(node)]) for node in range(8)]
            report["rank_files"][label] = files
            expected = dict(reference_passed=True, cases=1, csv=8, clocks=8)
            if all(part == expected for part in files):
                parts = [inspect(node, resume.COLLECT, [folder, "latency", str(node), "64"]) for node in range(8)]
                stats = resume.summarize("latency", [64], [json.dumps(part) for part in parts])
                report["archive_latency_us"][label] = stats[64]
    finally:
        if resume.client is not None:
            resume.client.close()
    times = report["archive_latency_us"]
    if tail.V0 in times:
        candidates = {label: cases["64"] for label, cases in report["recorded"]["latency_us"].items()}
        candidates.update(times)
        report["paired_p50_gain_us"] = {k: round(times[tail.V0]["p50"] - v["p50"], 3)
                                        for k, v in candidates.items() if k != tail.V0}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    print(json.dumps(recover(parser.parse_args().args_file.parent), separators=(",", ":")))
