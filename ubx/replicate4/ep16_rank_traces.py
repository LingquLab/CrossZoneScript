"""Benchmark EP16 with full profiling and save one final-round trace per rank."""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
import shlex
import tarfile

import benchmark
import ep16_performance


def save_rank_traces(host, destination, directory, summary, expected):
    names = [f"rank{rank}/dispatch.last.trace.json" for rank in range(16)]
    command = shlex.join(["tar", "-czf", "-", "-C", str(directory), *names])
    archive = benchmark.ssh(host, command, timeout=180, stage="copy final EP16 rank traces")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as stream:
        members = stream.getmembers()
        assert len(members) == len(names) and {member.name for member in members} == set(names)
        for rank, name in enumerate(names):
            member = stream.getmember(name)
            assert member.isfile() and member.size == expected[rank]["bytes"]
            data = stream.extractfile(member).read()
            trace = json.loads(data)
            metadata = trace["metadata"]
            assert (metadata["revision"], metadata["bs"], metadata["round"], metadata["logical_rank"]) == (
                summary["revision"], summary["bs"], 59, rank)
            assert metadata["route_sha256"] == summary["route_sha256"]
            events = trace["traceEvents"]
            assert len(events) == expected[rank]["events"]
            assert {event["pid"] for event in events} == {rank}
            assert {event["tid"] for event in events if event["name"] == "thread_name"} == set(range(56))
            local = destination / name
            local.parent.mkdir(parents=True, exist_ok=True)
            temporary = local.with_suffix(".tmp")
            temporary.write_bytes(data)
            temporary.replace(local)


def run(args):
    destination = Path(args["destination"])
    report = ep16_performance.run(dict(args, profile_mode="full"))
    host = report["host"]
    payload = Path(__file__).with_name("ep16_last_trace_remote.py").read_bytes()
    traces = {}
    for bs in args["batch_sizes"]:
        summary = json.loads((destination / f"bs{bs}.json").read_bytes())
        directory = PurePosixPath(summary["remote_results"])
        command = shlex.join(["python3", "-", "--split-ranks", str(directory.parent), directory.name])
        receipt, = json.loads(benchmark.ssh(host, command, payload=payload, timeout=120,
                                            stage="export final EP16 rank traces"))
        assert receipt["bs"] == bs and len(receipt["ranks"]) == 16
        save_rank_traces(host, destination / f"bs{bs}", directory, summary, receipt["ranks"])
        traces[bs] = dict(files=16, events=sum(rank["events"] for rank in receipt["ranks"]))
    return dict(revision=report["revision"], host=host, profile_mode="full", last_round=59,
                warmup=report["warmup"], measured=report["measured"], columns=report["columns"],
                cases=report["cases"], traces=traces, directory=str(destination))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(run(args), separators=(",", ":")))
