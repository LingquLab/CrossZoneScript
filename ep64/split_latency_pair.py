"""Compare the fixed 512-byte split, URMA V0 and full last-block MTE after R37."""
import argparse
import json
import os
import re
import secrets
import shlex
import sys
from pathlib import Path

import split_prefix_validation as split
from last_block_v0_sentinel import chunks_by_route
from native_receive_owners import wait_for_previous
from native_saved_tail import read
from r33_failed_workers import sample_log
from ready_tail_and_checkpoint import measure
from reduce_stage_pairs import read_node
from reduce_window import followup, upstream_v0


LABELS = (split.SPLIT, split.V0, split.ALL)
BATCHES = [64, 128]


def make_plan(old, scratch):
    assert (old["run"], old["candidate"], old["base"]) == (split.RUN + "-paired", split.SHA, split.BASE)
    endpoints = {c["label"]: c for c in old["comparison"] if c["kind"] == "latency"}
    expected = (split.HEADER, upstream_v0(old["run"])["kernel_sha256"],
                "b969f84aaef182599052ed9128c0d1196d99c42a24565d9c93715aca60207206")
    for label, header, percent in zip(LABELS, expected, (50, 0, 100)):
        assert endpoints[label]["kernel_sha256"] == header and old["last_block_mte_percent"][label] == percent
    assert old["check_before_timing"] and not old.get("split_snapshot_cases")
    cases = [dict(endpoints[label], bs=BATCHES) for label in LABELS]
    cases.append(dict(cases[0], kind="timer"))
    plan = followup(old, "after-r37", cases, 39471)
    plan.update(bs=BATCHES, built_stage="failed:comparison", after_terminal=["failed:comparison"],
                observe_worker_termination=True, stop_on_error=False, matched_bs64_windows=False)
    plan["worker_paths"] = {"1": dict(output=scratch + "/output", tmpdir=scratch + "/tmp",
                                    timer_tests=scratch + "/tests",
                                    caches={label: scratch + "/jit-" + label for label in LABELS})}
    return plan


def scratch_command(plan, scratch):
    paths = plan["worker_paths"]["1"]
    timer, = [c for c in plan["comparison"] if c["kind"] == "timer"]
    checkout = timer["checkout"]
    # The generated timer driver resolves its reference implementation relative to __file__.
    resources = ("third-party", "tests/utils.py", "tests/ep64-clock-align.default")
    commands = ["set -eu", shlex.join(["mkdir", "-m", "700", "--", scratch]),
                shlex.join(["mkdir", "--", paths["tmpdir"], paths["timer_tests"]])]
    for name in resources:
        commands.append(shlex.join(["ln", "-s", "--", checkout + "/" + name, scratch + "/" + name]))
    for name in ("third-party/tilelang_ops/swiglu_apply_weight_to_fp8.py", *resources[1:]):
        commands.append(shlex.join(["test", "-f", scratch + "/" + name]))
    return "\n".join(commands)


def completed_shapes(folder, node):
    passed = set()
    current = None
    log = folder / "worker.log"
    if log.is_file():
        with log.open(errors="replace") as stream:
            for line in stream:
                case = re.search(r"\[\s*\d+/\d+\]\s+H/I=.*?\btokens=\s*(\d+)\b", line)
                if case:
                    current = int(case[1])
                if current is not None and re.search(r"(?:^|\s)PASS\s*$", line):
                    passed.add(current)
                    current = None
    ready = []
    for batch in sorted(passed):
        cases = list(folder.glob(f"case*_bs{batch}_shared1"))
        if batch in BATCHES and len(cases) == 1 and all(
            (cases[0] / f"rank{rank:04d}_{kind}").is_file()
            for rank in range(8 * node, 8 * node + 8)
            for kind in ("msprof.csv", "clock_samples.json")
        ):
            ready.append(batch)
    return ready


def recover_partial(resume, plan, failed_labels):
    import inspect
    # Only this standard-library reader runs inside the worker container.
    probe = ("import json,re,sys\nfrom pathlib import Path\nBATCHES=[64,128]\n" +
             inspect.getsource(completed_shapes) +
             "\nprint(json.dumps(dict(ready=completed_shapes(Path(sys.argv[1]),int(sys.argv[2])))))")
    recovered = {}
    incomplete = {}
    def invoke(node, label, script, *args):
        folder = resume.node_output(node) + "/latency-" + label
        command = shlex.join(["nice", "-n", "19", plan["python"], "-B", "-c", script, folder, *args])
        result, = read_node(resume, node, command)
        return result
    resume.client = None
    try:
        for label in failed_labels:
            available = set(BATCHES)
            for node in range(8):
                available.intersection_update(invoke(node, label, probe, str(node))["ready"])
                if not available:
                    break
            for batch in sorted(available):
                try:
                    parts = [invoke(node, label, resume.COLLECT, "latency", str(node), str(batch)) for node in range(8)]
                    stats = resume.summarize("latency", [batch], [json.dumps(part) for part in parts])
                except (RuntimeError, AssertionError) as exc:
                    incomplete.setdefault(label, {})[str(batch)] = str(exc) or type(exc).__name__
                    continue
                recovered.setdefault(label, {})[str(batch)] = stats[batch]
    finally:
        if resume.client is not None:
            resume.client.close()
    return recovered, incomplete


def main(directory):
    wait_for_previous(directory, "ep64-r37-node1-shm-retry", seconds=43200)
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs"
    source = directory.parents[2] / "ep64-last-block-split-prefix-1d7210d" / "1/execution"
    scratch = "/dev/shm/dg-split-pair-" + secrets.token_hex(8)
    plan = make_plan(read(source / (split.RUN + "-paired.json")), scratch)
    if (root / plan["run"] / "state.json").exists():
        raise RuntimeError("Split pair already has benchmark state")
    manifest = directory / (plan["run"] + ".json")
    manifest.write_text(json.dumps(plan), encoding="utf-8")
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    with resume.connect() as resume.client:
        rc, output = resume.run_node(1, resume.docker(scratch_command(plan, scratch)), 60)
    resume.client = None
    if rc:
        (directory / "node1-scratch.log").write_text(output, encoding="utf-8")
        raise RuntimeError(f"Node 1 split timer scratch preparation failed (rc={rc})")
    state = measure(directory, plan)
    failures = state.get("failures", {})
    times = dict(state["latency_us"])
    for label in times:
        assert state["correctness"][label] == dict(reference="DeepEP + grouped GEMMs", ranks=64,
                                                   bs=BATCHES, routing="balanced")
    failed_labels = [label for label in LABELS if "failed:latency-" + label in failures]
    partial, incomplete = recover_partial(resume, plan, failed_labels)
    times.update(partial)
    gains = {bs: {label: round(base["p50"] - sizes[bs]["p50"], 3)
                  for label, sizes in times.items() if label != split.V0 and bs in sizes}
             for bs, base in times.get(split.V0, {}).items()}
    report = dict(run=plan["run"], split=split.SHA, full=split.PARENT, urma=split.BASE, latency_us=times,
                  gain_vs_urma_p50_us=gains, recovered_batches={k: list(v) for k, v in partial.items()},
                  incomplete_samples=incomplete)
    if split.SPLIT in state["timer"]:
        arch = read(root / split.PREVIOUS / "state.json")
        assert (arch["candidate"], arch["base"]) == (split.PARENT, split.BASE)
        timers = {split.V0: arch["timer"][split.V0], split.SPLIT: state["timer"][split.SPLIT]}
        report["route_reference_run"] = split.PREVIOUS
        report["split_timer"] = {}
        for batch in BATCHES:
            b = str(batch)
            routes = chunks_by_route({"timer": timers}, b, (split.V0, split.SPLIT))[split.SPLIT]
            fleet = timers[split.SPLIT][b]["fleet"]
            assert fleet["byte_count_source"] == "expert_recv_count" and fleet["nonself_payload_bytes"] == batch*3870720
            report["split_timer"][b] = dict(routes=routes, first_send_to_kernel_end_us=fleet["first_send_to_kernel_end_us"],
                                             nonself_payload_GBs_per_rank=fleet["nonself_payload_GBs_per_rank"])
    if failures:
        report["failed_workers"] = {}
        for key, workers in failures.items():
            grouped = {}
            for w in workers:
                path = root / plan["run"] / (key.removeprefix("failed:") + "-" + str(w["node"]) + ".log")
                log = sample_log(path)
                group = json.dumps(dict(rc=w["rc"], phase=log.get("phase", {}).get("phase"),
                                        signals=log.get("signals", []), diagnostics=log.get("diagnostics", [])[:1]))
                grouped.setdefault(group, []).append(w["node"])
            report["failed_workers"][key] = [dict(nodes=nodes, **json.loads(g)) for g, nodes in grouped.items()]
    (directory / "split_pair_result.json").write_text(json.dumps(report), encoding="utf-8")
    print(json.dumps(report, separators=(",", ":")), file=sys.stderr if failures else sys.stdout)
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    raise SystemExit(main(parser.parse_args().args_file.parent))
