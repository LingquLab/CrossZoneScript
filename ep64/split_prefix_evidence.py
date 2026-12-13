"""Read the completed split-row snapshots and the four failed timing cases."""
import argparse
import json
import os
import shlex
import sys
from pathlib import Path

import r33_failed_workers
from native_saved_tail import BASE, read
from reduce_stage_pairs import read_node
from split_prefix_validation import ALL, PARENT, RUN, SHA, SPLIT, V0

TASK = "ep64-last-block-split-prefix-1d7210d"
TIMED = RUN + "-paired"
CASES = (V0, ALL, SPLIT, "native-mte-512")
ROUTES = {"tail_cross_host", "tail_in_host", "prefix_cross_host", "prefix_in_host"}


def snapshot_report(original, plan, state):
    with (original / "stdout.log").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.startswith("{"):
                continue
            row = json.loads(line)
            if (row.get("run"), row.get("candidate"), row.get("parent")) == (RUN, SHA, PARENT) and "snapshots" in row:
                break
        else:
            raise ValueError("No matching snapshot summary in original task")
    checks = row["reference_checks"]
    assert checks == state["correctness"]
    assert checks["stock-split"] == dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64,128], routing="balanced")
    assert set(checks) <= {c["label"] for c in plan["comparison"]}
    for label, check in checks.items():
        assert check == dict(reference="DeepEP + grouped GEMMs", ranks=64, routing="balanced",
                             bs=[128,64] if label == "split-bs128-first" else [64,128])
    snapshots = row["snapshots"]
    assert set(snapshots) == set(plan["split_snapshot_cases"])
    for sizes in snapshots.values():
        assert set(sizes) <= {"64", "128"}
        for bs, data in sizes.items():
            ranks = data["ranks"]
            assert type(ranks) is int and 0 < ranks <= 64
            routes = data["transport_rows_and_mismatches_by_chunk"]
            assert set(data) == {"ranks", "transport_rows_and_mismatches_by_chunk", "output_replay_element_mismatches_by_chunk"}
            assert set(routes) <= ROUTES and sum(v[0] for v in routes.values()) == ranks * 6 * int(bs)
            for counts in routes.values():
                assert len(counts) == 21 and all(type(n) is int and 0 <= n <= counts[0] for n in counts)
            replay = data["output_replay_element_mismatches_by_chunk"]
            assert len(replay) == 20 and all(type(n) is int and 0 <= n <= ranks*int(bs)*256 for n in replay)
    return dict(reference_checks=checks, snapshots=snapshots)


def worker_failures(state, folder, workers=None):
    result = {}
    for failed, entries in state.get("failures", {}).items():
        tag = failed.removeprefix("failed:")
        assert tag in {"latency-"+c for c in CASES} | {"check-"+c for c in
                      ("stock-split","parent-full","parent-split",SPLIT,"split-bs128-first")}
        groups = {}
        for entry in entries:
            node = entry["node"]
            assert type(node) is int and 0 <= node < 8
            report = dict(rc=entry["rc"], saved=r33_failed_workers.sample_log(folder / f"{tag}-{node}.log"))
            if workers is not None:
                worker = workers[node][tag]
                report["worker"] = {k:v for k,v in worker.items() if report["saved"].get(k) != v}
            key = json.dumps(report, sort_keys=True)
            groups.setdefault(key, []).append(node)
        result[tag] = [dict(nodes=nodes, **json.loads(key)) for key, nodes in groups.items()]
    return result


def main(directory):
    original = directory.parents[2] / TASK / "1" / "execution"
    receipt = read(original / "execution.json")
    assert (receipt["status"], receipt["exit_code"]) == ("EXITED", 1)
    manifest = original / (TIMED + ".json")
    timed_plan = read(manifest)
    plan = read(original / (RUN + ".json"))
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    state = read(root / RUN / "state.json")
    timed = read(root / TIMED / "state.json")
    for name, conf, saved in ((RUN,plan,state),(TIMED,timed_plan,timed)):
        assert (conf["run"],conf["candidate"],conf["base"]) == (name,SHA,BASE)
        assert (saved["candidate"], saved["base"]) == (SHA,BASE)
    assert timed_plan["built_run"] == RUN and timed["stage"] == "failed:comparison"
    tags = ["latency-" + c for c in CASES]
    assert set(timed["failures"]) == {"failed:" + tag for tag in tags}
    result = dict(run=RUN, candidate=SHA, parent=PARENT, urma=BASE, paired_stage=timed["stage"],
                  **snapshot_report(original, plan, state))
    result["snapshot_failures"] = worker_failures(state, root / RUN)

    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    probe = Path(r33_failed_workers.__file__).read_text(encoding="utf-8")
    command = shlex.join([plan["python"], "-c", probe, "--root", resume.run_output, "--cases", *tags])
    workers = {}
    resume.client = None
    try:
        for node in range(8):
            try:
                sample, = read_node(resume, node, command)
                workers[node] = sample["cases"]
            except (OSError, EOFError, RuntimeError) as exc:
                workers[node] = {tag: {"read_error": type(exc).__name__} for tag in tags}
    finally:
        if resume.client is not None:
            resume.client.close()
    result["paired_failures"] = worker_failures(timed, root / TIMED, workers)
    output = json.dumps(result, separators=(",", ":"), allow_nan=False)
    if len(output.encode()) > 60000:
        for group in (result["snapshot_failures"], result["paired_failures"]):
            for entries in group.values():
                for entry in entries:
                    for field in ("saved", "worker"):
                        entry.get(field, {}).pop("diagnostics", None)
        output = json.dumps(result, separators=(",", ":"), allow_nan=False)
    assert len(output.encode()) <= 65536
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(parser.parse_args().args_file.parent)
