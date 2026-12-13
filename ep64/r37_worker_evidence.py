"""Read the R37 retry's worker failure and count any surviving BS128 trace files."""
import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path


def worker_evidence(folder, node):
    result = {"trace_files": {}, "worker_log": (folder / "worker.log").is_file()}
    for suffix in ("timer.csv", "timer.json", "clock_samples.json"):
        files = folder.glob(f"case*_bs128_shared1/rank*_{suffix}*")
        result["trace_files"][suffix] = sum(p.is_file() and p.stat().st_size > 0 for p in files)
    if node == 1 and result["worker_log"]:
        result["error"] = error_details(folder / "worker.log")
        result["space_mib"] = {}
        for label, path in (("tmp", "/tmp"), ("worker_output", folder)):
            fs = os.statvfs(path)
            result["space_mib"][label] = fs.f_bavail * fs.f_frsize // 2**20
    return result


def error_details(log):
    if not log.is_file():
        return {"log_missing": True}
    with log.open("rb") as stream:
        stream.seek(max(log.stat().st_size - 256 * 1024, 0))
        content = stream.read().decode(errors="replace")
    blocks = re.split(r"-- Process (\d+) terminated with the following error:", content)
    text = blocks[-1]
    frames = re.findall(r'File "(?:[^"]*[/\\])?([^"/\\]+\.py)", line (\d+)(?:, in ([\w.<>]+))?', text)
    messages = []
    for line in text.splitlines():
        line = re.sub(r"^\s*\[rank\d+\]:\s*", "", line).strip()
        if not re.match(r"^(?:[\w.]+(?:Error|Exception)|Error|Exception)(?:\s*:|$)|^(?:Error Message|The error info|The possible cause|error code|ErrCode|errorStr)\s*:", line, re.I):
            continue
        if re.search(r"password|credential|secret|bearer\s|authorization|token[=:\s]|https?://|BEGIN .*KEY", line, re.I):
            continue
        line = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<host>", line)
        line = re.sub(r"0x[0-9a-fA-F]{8,}", "<address>", line)
        line = re.sub(r"[\x00-\x1f\x7f]", " ", line)[:300]
        if line not in messages:
            messages.append(line)
    return dict(local_process=int(blocks[-2]) if len(blocks) > 1 else None, frames=frames[-8:],
                messages=messages[-8:])


def collect(directory):
    import native_submit_stages as stages
    from native_saved_tail import read
    from r37_shm_retry import RUN
    from reduce_stage_pairs import read_node

    execution = directory.parents[2] / "ep64-r37-node1-shm-retry" / "1/execution"
    manifest = execution / (RUN + ".json")
    plan = read(manifest)
    assert read(execution / "execution.json")["status"] == "EXITED"
    assert (plan["run"], plan["candidate"], plan["base"]) == (RUN, stages.SHA, stages.tail.BASE)
    archive = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs" / RUN
    state = read(archive / "state.json")
    tag = "timer-" + stages.LABEL
    assert (state["candidate"], state["stage"]) == (stages.SHA, "failed:comparison")
    workers = state["failures"]["failed:" + tag]
    assert {w["node"]: w["rc"] for w in workers} == {n: 1 if n == 1 else 143 for n in range(8)}
    result = dict(run=RUN, candidate=stages.SHA, archived_node1=error_details(archive / (tag + "-1.log")),
                  validated_timer=list(state["timer"]), nodes={})
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    program = Path(__file__).read_text(encoding="utf-8")
    resume.client = None
    errors = {}
    try:
        for node in (1, 0, 2, 3, 4, 5, 6, 7):
            folder = resume.node_output(node) + "/" + tag
            command = shlex.join(["nice", "-n", "19", plan["python"], "-I", "-B", "-c", program,
                                  "--folder", folder, "--node", str(node)])
            try:
                result["nodes"][node], = read_node(resume, node, command)
            except (RuntimeError, EOFError, OSError) as exc:
                errors[node] = type(exc).__name__
    finally:
        if resume.client is not None:
            resume.client.close()
    if errors:
        result["read_errors"] = errors
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--node", type=int)
    args = parser.parse_args()
    if args.folder is not None:
        print(json.dumps(worker_evidence(args.folder, args.node), separators=(",", ":")))
    else:
        result = collect(args.args_file.parent)
        failed = "read_errors" in result or not (result["archived_node1"].get("messages") or
                                                 result["nodes"].get(1, {}).get("error", {}).get("messages"))
        print(json.dumps(result, separators=(",", ":")), file=sys.stderr if failed else sys.stdout)
        raise SystemExit(int(failed))
