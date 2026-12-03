"""Read the exact measured EP16 run and emit byte and time aggregates."""
import hashlib
import json
from pathlib import Path
import struct
import sys


REVISION = "ca64da4025aa9ef9cb9406acb3641a38579713dc"
RANKS = 16
EXPERTS_PER_RANK = 24
TOP_K = 8
SLOT_BYTES = 4096
WARMUP = 10
MEASURED = 50
SEND_CORES = set(range(16, 40))
RECV_CORES = set(range(56)) - SEND_CORES
SEND_ISSUE, SEND_DRAIN = 1312, 1547
RECV_ISSUE, RECV_DRAIN = 1141, 1545
EVENT = struct.Struct("<QQ")
RUNS = {32: 2459690, 64: 3937286, 128: 6919180, 256: 13043648}


def load_case(root, bs, event_count):
    candidates = sorted(root.glob(f"bs{bs}-full*"))
    for directory in candidates:
        summary_path = directory / "summary.json"
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text())
            if summary.get("event_count") == event_count:
                assert summary["passed"] and summary["stage_details_enabled"]
                assert (summary["profile_mode"], summary["bs"], summary["ep_size"],
                        summary["warmup"], summary["measured"]) == ("full", bs, RANKS, WARMUP, MEASURED)
                return directory, summary
    raise ValueError(f"no matching BS{bs} summary")


def routing(path, route_hash, bs):
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == route_hash
    expert_ids = [expert for (expert,) in struct.iter_unpack("<I", raw)]
    assert len(expert_ids) == RANKS * bs * TOP_K
    remote_out = [0] * RANKS
    total_in = [0] * RANKS
    for index, expert in enumerate(expert_ids):
        assert 0 <= expert < RANKS * EXPERTS_PER_RANK
        source, target = index // (bs * TOP_K), expert // EXPERTS_PER_RANK
        total_in[target] += 1
        remote_out[source] += source != target
    return remote_out, total_in


def window(raw, row, cores, issue_tag, drain_tag):
    first, last, total_issues = [], [], 0
    for core in sorted(cores):
        offset, count = row["event_ranges"][core]
        limit = offset + count * EVENT.size
        assert 0 <= offset <= limit <= len(raw)
        start, end, issues = None, None, 0
        for encoded, tick in EVENT.iter_unpack(raw[offset:limit]):
            tag = encoded & 65535
            if tag == issue_tag:
                if start is None:
                    start = tick
                issues += 1
            elif tag == drain_tag:
                assert end is None
                end = tick
        if start is not None:
            core_start, core_end = row["cores"][core]
            assert core_start <= start < end <= core_end
            first.append(start)
            last.append(end)
        total_issues += issues
    return min(first), max(last), total_issues


def analyze(root, bs, event_count, send_cores=SEND_CORES, recv_cores=RECV_CORES):
    directory, summary = load_case(root, bs, event_count)
    remote_out, total_in = routing(root / "fixtures" / "ep16" / f"bs{bs}" / "expert_ids.bin",
                                  summary["route_sha256"], bs)
    send_ticks, receive_ticks, pipeline_ticks, counted = 0, 0, 0, 0
    for rank in range(RANKS):
        worker = directory / f"rank{rank}"
        raw = memoryview((worker / "events.bin").read_bytes())
        counted += len(raw) // EVENT.size
        rows = (worker / "rounds.jsonl").read_text().splitlines()
        assert len(rows) == WARMUP + MEASURED
        for index, line in enumerate(rows[WARMUP:], WARMUP):
            row = json.loads(line)
            assert (row["rank"], row["round"], row["bs"], row["profile_mode"], row["verified"]) == (
                rank, index, bs, "full", True)
            send_start, send_end, sent = window(raw, row, send_cores, SEND_ISSUE, SEND_DRAIN)
            recv_start, recv_end, received = window(raw, row, recv_cores, RECV_ISSUE, RECV_DRAIN)
            assert sent == bs * TOP_K and received == total_in[rank], (bs, rank, index, sent, received)
            send_ticks += send_end - send_start
            receive_ticks += recv_end - recv_start
            pipeline_ticks += max(send_end, recv_end) - send_start
    assert counted == event_count
    remote_bytes = sum(remote_out) * MEASURED * SLOT_BYTES
    output_bytes = sum(total_in) * MEASURED * SLOT_BYTES
    samples = RANKS * MEASURED
    windows = (
        (send_ticks, remote_bytes), (receive_ticks, output_bytes), (pipeline_ticks, output_bytes),
    )
    return dict(remote_rows=sum(remote_out), all_rows=sum(total_in), stages=[
        [round(ticks / samples / 1000, 3), round(byte_count / ticks, 2)]
        for ticks, byte_count in windows
    ])


def main():
    root = Path(sys.argv[1])
    revision, runs, send_cores, recv_cores = REVISION, RUNS, SEND_CORES, RECV_CORES
    if len(sys.argv) > 2:
        args = json.loads(sys.argv[2])
        revision = args["revision"]
        runs = {int(bs): count for bs, count in args["counts"].items()}
        assert args["forwarders"] in (8, 12, 16, 40)
        send_cores, recv_cores = range(args["forwarders"]), range(40, 56)
    assert (root / "build-revision").read_text().strip() == revision
    print(json.dumps(dict(revision=revision, samples=RANKS * MEASURED, slot_bytes=SLOT_BYTES,
                          stages=["send_remote", "receive_output", "pipeline_output"],
                          cases={bs: analyze(root, bs, count, send_cores, recv_cores) for bs, count in runs.items()}),
                     separators=(",", ":")))


if __name__ == "__main__":
    main()
