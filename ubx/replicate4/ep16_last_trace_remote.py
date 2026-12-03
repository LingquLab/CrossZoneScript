"""Export the last measured round as a Chrome/Perfetto trace on the NPU host."""
import json
import re
from pathlib import Path
import struct
import sys


def event_names(root):
    header = root / "source/dispatch/dispatch-release/include/ubx/sender_profile.h"
    body = header.read_text(encoding="utf-8").split("enum Event : uint32_t {", 1)[1].split("};", 1)[0]
    return {int(number): name for name, number in re.findall(r"(\w+)\s*=\s*(\d+)", body)}


def core_events(raw, row, rank, core, origin, names, route_publish=True):
    start, end = row["cores"][core]
    offset, count = row["event_ranges"][core]
    raw.seek(offset)
    data = raw.read(count * 16)
    assert offset % 16 == 0 and count > 0 and len(data) == count * 16
    role = "forwarder" if core < 40 else "receiver"
    yield dict(ph="M", name="thread_name", pid=rank, tid=core, args={"name": f"AIV {core:02d} / {role}"})
    pending, tags = {}, set()
    for packed, tick in struct.iter_unpack("<QQ", data):
        assert start <= tick <= end
        event = packed & 65535
        tags.add(event)
        name = names.get(event, f"event_{event}")
        args = dict(event_id=event, token=(packed >> 16) & 65535,
                    route=(packed >> 32) & 255, fragment=(packed >> 40) & 65535)
        record = dict(name=name, pid=rank, tid=core, cat=role, ts=(tick - origin) / 1000, args=args)
        if name.endswith("Begin") and names.get(event + 1) == name[:-5] + "End":
            assert event not in pending
            pending[event] = record
        elif name.endswith("End") and event - 1 in pending:
            opening = pending.pop(event - 1)
            opening["args"].update(end_event_id=event, end_token=args["token"],
                                   end_route=args["route"], end_fragment=args["fragment"])
            opening.update(name=name[:-3], ph="X", dur=round(record["ts"] - opening["ts"], 6))
            yield opening
        else:
            yield dict(record, ph="i", s="t")
    for record in pending.values():
        yield dict(record, ph="i", s="t")
    expected = {1, 2, 1000, 1001}
    expected |= {60, 61, 1546, 1547} if core < 40 else {12, 13, 1542, 1543, 1544, 1545}
    if route_publish and core < 16 and core != rank:
        expected |= {1540, 1541}
    assert expected <= tags, (rank, core, sorted(expected - tags))
    if not route_publish:
        assert tags.isdisjoint({1540, 1541}), (rank, core)


def write_trace(result, trace, metadata):
    temporary = result.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        json.dump(dict(traceEvents=trace, displayTimeUnit="us", metadata=metadata), output, separators=(",", ":"))
    temporary.replace(result)
    return dict(events=len(trace), bytes=result.stat().st_size)


def export(root, directory, split_ranks=False):
    summary = json.loads((directory / "summary.json").read_text())
    bs, round_id = summary["bs"], summary["warmup"] + summary["measured"] - 1
    assert (summary["ep_size"], summary["profile_mode"], summary["passed"],
            summary["stage_details_enabled"], round_id) == (16, "full", True, True, 59)
    names = event_names(root)
    trace, saved = [], []
    metadata = dict(revision=(root / "build-revision").read_text().strip(), ep_size=16,
                    bs=bs, round=round_id, ranks=16, cores_per_rank=56, clock_aligned=False,
                    timestamp_origin="first AIV entry per rank", route_sha256=summary["route_sha256"])
    for rank in range(16):
        worker = directory / f"rank{rank}"
        rows = (worker / "rounds.jsonl").read_text().splitlines()
        assert len(rows) == round_id + 1
        row = json.loads(rows[-1])
        assert (row["rank"], row["round"], row["bs"], row["profile_mode"], row["verified"]) == (
            rank, round_id, bs, "full", True)
        assert len(row["cores"]) == len(row["event_ranges"]) == 56
        origin = min(start for start, _ in row["cores"])
        rank_trace = [dict(ph="M", name="process_name", pid=rank, tid=0, args={"name": f"Rank {rank:02d}"})]
        with (worker / "events.bin").open("rb") as raw:
            for core in range(56):
                rank_trace.extend(core_events(raw, row, rank, core, origin, names, route_publish=not split_ranks))
        if split_ranks:
            result = worker / "dispatch.last.trace.json"
            saved.append(write_trace(result, rank_trace, dict(metadata, logical_rank=rank)))
        else:
            trace.extend(rank_trace)
    if split_ranks:
        return dict(bs=bs, ranks=saved)
    return dict(bs=bs, **write_trace(directory / "dispatch.last.trace.json", trace, metadata))


if __name__ == "__main__":
    arguments = sys.argv[1:]
    split_ranks = arguments[0] == "--split-ranks"
    if split_ranks:
        arguments.pop(0)
    root = Path(arguments[0])
    print(json.dumps([export(root, root / run, split_ranks) for run in arguments[1:]], separators=(",", ":")))
