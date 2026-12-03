"""Complete the EP16 full profile run and store its last traces on green Windows."""
import argparse
import json
from pathlib import Path, PurePosixPath
import shlex
import time

import benchmark
import build
import ep16_performance


TASK = "ep16-7b58997-forward40-all-bs-full"


def wait_previous(destination, sizes):
    receipt = Path.cwd() / "runs" / TASK / "1" / "execution" / "execution.json"
    deadline = time.monotonic() + 2400
    start_deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if all((destination / f"bs{bs}.json").is_file() for bs in sizes):
            return
        if receipt.is_file():
            try:
                status = json.loads(receipt.read_text(encoding="utf-8")).get("status")
            except json.JSONDecodeError:
                status = None
            if status == "EXITED":
                return
        elif time.monotonic() >= start_deadline:
            return
        time.sleep(5)
    raise RuntimeError("previous EP16 benchmark still running")


def run(args):
    destination = Path(args["destination"])
    sizes = args["batch_sizes"]
    wait_previous(destination, sizes)
    report = ep16_performance.run(dict(args, retry=8, profile_mode="full"))
    summaries = [json.loads((destination / f"bs{bs}.json").read_text(encoding="utf-8")) for bs in sizes]
    runs = [PurePosixPath(summary["remote_results"]) for summary in summaries]
    root = runs[0].parent
    assert all(directory.parent == root for directory in runs)
    payload = Path(__file__).with_name("ep16_last_trace_remote.py").read_bytes()
    host = report["host"]
    command = shlex.join(["python3", "-", str(root), *(directory.name for directory in runs)])
    traces = json.loads(benchmark.ssh(host, command, payload=payload, timeout=120, stage="EP16 last trace export"))
    for directory, trace, summary in zip(runs, traces, summaries):
        subdir = destination / f'bs{trace["bs"]}'
        subdir.mkdir(exist_ok=True)
        local = subdir / "dispatch.last.trace.json"
        temporary = local.with_suffix(".tmp")
        source = f"root@{host}:{directory / local.name}"
        build.remote(host, build.SSH.with_name("scp.exe"), source, str(temporary), timeout=180)
        assert temporary.stat().st_size == trace["bytes"]
        with temporary.open(encoding="utf-8") as stream:
            document = json.load(stream)
        meta = document["metadata"]
        assert (meta["revision"], meta["bs"], meta["round"], meta["ranks"], meta["cores_per_rank"]) == (
            report["revision"], trace["bs"], 59, 16, 56)
        assert meta["route_sha256"] == summary["route_sha256"]
        assert len(document["traceEvents"]) == trace["events"]
        assert {row["pid"] for row in document["traceEvents"]} == set(range(16))
        temporary.replace(local)
    return dict(revision=report["revision"], profile_mode="full", last_round=59, ranks=16, cores_per_rank=56,
                cases=report["cases"], columns=report["columns"], traces=traces, directory=str(destination))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    print(json.dumps(run(args), separators=(",", ":")))
