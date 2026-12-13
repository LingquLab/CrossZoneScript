"""Inspect saved evidence for the EP64 512-byte last-block split comparison."""
import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path


def summarize_log(log):
    cases = []
    for line in log.splitlines():
        case = re.search(r"\[\s*\d+/\s*\d+\].*?\btokens=\s*(64|128)\b", line)
        if case:
            cases.append({"bs": int(case[1]), "pass_marker": False})
        if cases and re.search(r"\bPASS\s*$", line):
            cases[-1]["pass_marker"] = True
    patterns = {
        "clock": r"clock calibration failed",
        "reference": r"(?:AssertionError:.*(?:output|diff|expert counts)|output differs in run)",
        "compile": r"fatal error:|error: no matching|error: static assertion",
        "device": r"AICORE_ERROR|device error type|vector core exception|aicore execution",
        "timeout": r"(?i)\btimeout\b|\btimed out\b",
        "signal": r"signal SIG(?:KILL|SEGV|ABRT)",
        "connection": r"Connection reset|Connection refused|Connect failed",
        "disk_full": r"No space left on device",
    }
    frames = re.findall(r'File "[^"]*[/\\]([\w.-]+\.py)", line (\d+), in ([\w<>]+)', log)
    diffs = re.findall(r"AssertionError: (?:end-to-end output: diff|per-token output: max_diff)=([0-9.eE+\-]+|nan|inf)", log)
    return dict(cases=cases, signatures=[k for k, p in patterns.items() if re.search(p, log)],
                reference_diff=list(dict.fromkeys(diffs))[:4], frames=list(dict.fromkeys(frames))[-5:])


def read_worker(folder):
    path = folder / "worker.log"
    if not path.is_file():
        return {"worker_log": False}
    with path.open("rb") as stream:
        head = stream.read(131072)
        if path.stat().st_size > len(head):
            stream.seek(max(len(head), path.stat().st_size - 262144))
            head += b"\n" + stream.read(262144)
    result = summarize_log(head.decode(errors="replace"))
    result["sample_files"] = {bs: sum(1 for _ in folder.glob(f"case*_bs{bs}_shared1/rank*_msprof.csv"))
                              for bs in (64, 128)}
    return result


def collect(directory):
    from last_block_transport import ALL, BASE, SPLIT, V0
    from last_block_v0_sentinel import NATIVE, RUN, SHA
    from native_saved_tail import read
    from reduce_stage_pairs import read_node

    folder = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs" / RUN
    state = read(folder / "state.json")
    task = "ep64-last-block-512-and-native-2900fc8"
    manifest = directory.parents[2] / task / "1" / "execution" / (RUN + ".json")
    plan = read(manifest)
    assert (plan["candidate"], plan["control_build"]["revision"], plan["base"]) == (SHA, NATIVE, BASE)
    assert (state["candidate"], state["base"], plan["run"]) == (SHA, BASE, RUN)
    labels = (V0, ALL, SPLIT, "native-mte-512")
    reference = dict(reference="DeepEP + grouped GEMMs", ranks=64, routing="balanced", bs=[64, 128])
    latencies = {}
    for tag, samples in state["latency_us"].items():
        assert tag in labels and state["correctness"][tag] == reference and set(samples) == {"64", "128"}
        latencies[tag] = samples
    result = dict(run=RUN, candidate=SHA, stage=state["stage"], validated_latency_us=latencies,
                  failed_cases=list(state.get("failures", {})), split_workers=[])
    name = "latency-" + SPLIT
    workers = state.get("failures", {}).get("failed:" + name, [])
    if workers:
        sys.argv = [sys.argv[0], "--args-file", str(manifest)]
        import resume
        resume.client = None
        try:
            script = Path(__file__).read_text(encoding="utf-8")
            command = shlex.join([plan["python"], "-c", script, "--worker", resume.run_output + "/" + name])
            for row in workers:
                node = row["node"]
                assert isinstance(node, int) and 0 <= node < 8
                record = dict(node=node, rc=row["rc"])
                saved = folder / f"{name}-{node}.log"
                if saved.is_file():
                    record["saved"] = summarize_log(saved.read_text(encoding="utf-8", errors="replace"))
                try:
                    record["worker"], = read_node(resume, node, command)
                except (RuntimeError, OSError, EOFError) as error:
                    record["worker_read_error"] = type(error).__name__
                result["split_workers"].append(record)
        finally:
            if resume.client is not None:
                resume.client.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--worker", type=Path)
    group.add_argument("--args-file", type=Path)
    args = parser.parse_args()
    result = read_worker(args.worker) if args.worker else collect(args.args_file.parent)
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))
