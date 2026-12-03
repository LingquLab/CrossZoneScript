"""Measure EP32 relay and receiver windows from saved last-round full traces."""
import argparse
import json
import math
from pathlib import Path
import statistics


EXPECTED = {
    32: (4078, "6c0a4a6981aa3d64ca5690542e2be434c46e3b8c8f748a6ce8088f4093424cd9"),
    64: (8008, "bb01bdc9da4cf8862242f7c08bebee8265021bf70b2baac707660a9fd1277fe4"),
    128: (16352, "4bbc79d6720a4cc344b1de48fdbbc36dba93f859e2ade554bacbc37a8de2e5a7"),
}
REVISIONS = ("e0dad77832462e2f6d71560ce58d6f56d0e39aaf", "a860371cb29dfefe68cd69f2a43455e09aa61a7b")


def endpoints(event):
    return event["ts"], event["ts"] + event.get("dur", 0)


def rank_stats(path, revision, route_hash, rank):
    trace = json.loads(path.read_bytes())
    metadata = trace["metadata"]
    assert (metadata["revision"], metadata["route_sha256"], metadata["logical_rank"],
            metadata["round"], metadata["output_layout"]) == (
        revision, route_hash, rank, 59, "receiver_global_expert_order_v1")
    events = trace["traceEvents"]
    relay_bytes = 0
    receiver_bytes = 0
    relay_starts, relay_ends, receive_starts, receive_ends = [], [], [], []
    by_core = [[] for _ in range(56)]
    for event in events:
        core = event.get("tid", 56)
        if core < 56 and event.get("ph") in ("X", "i"):
            by_core[core].append(event)
    fallback_cores = 0
    for core, core_events in enumerate(by_core):
        if 16 <= core < 40:
            issues = [event for event in core_events if event["name"] == "send_mte3_issue"
                      and event["args"].get("item_unit") == "relay_slot"]
            if issues:
                drain = [event for event in core_events if event["name"] == "send_completion_wait"]
                assert len(drain) == 1
                relay_starts.append(min(event["ts"] for event in issues))
                relay_ends.append(endpoints(drain[0])[1])
                relay_bytes += sum(event["args"]["bytes"] for event in issues)
        else:
            issues = [event for event in core_events if event["name"] == "send_issue"
                      and "rows" in event["args"]]
            rows = sum(event["args"]["rows"] for event in issues)
            if rows:
                drains = [event for event in core_events if event["name"] == "final_output_drain"]
                gaps = [event for event in core_events if event["name"] == "token_load_issue_gap"]
                ready = [event for event in core_events if event["name"] == "first_receiver_payload_ready"]
                assert len(drains) == 1 and len(gaps) == rows - 1
                if not gaps:
                    assert len(ready) == 1
                    fallback_cores += 1
                receive_starts.append(min(event["ts"] for event in (gaps or ready)))
                receive_ends.append(endpoints(drains[0])[1])
                receiver_bytes += sum(event["args"]["bytes"] for event in issues)
    relay_time = max(relay_ends) - min(relay_starts)
    receiver_time = max(receive_ends) - min(receive_starts)
    assert relay_time > 0 and receiver_time > 0
    return relay_bytes, receiver_bytes, relay_time, receiver_time, fallback_cores


def calculate(directory, revision, bs, expected):
    relay_rows, route_hash = expected
    ranks = [rank_stats(directory / f"rank{rank}/dispatch.last.trace.json", revision, route_hash, rank)
             for rank in range(32)]
    relay, receive, relay_time, receive_time, fallback = map(sum, zip(*ranks))
    assert relay == relay_rows * 4096 and receive == 32 * bs * 8 * 4096
    return dict(revision=revision, round=59, ranks=32, stage_data=[
        [relay // 32, round(relay_time / 32, 3), round(relay / relay_time / 1000, 2)],
        [receive // 32, round(receive_time / 32, 3), round(receive / receive_time / 1000, 2)],
    ], one_row_receiver_cores=fallback)


def main(root):
    folders = (root / "dense-core-total-e0dad77", root / "hidden-scales-3sge-a860371")
    cases = {}
    for bs, expected in EXPECTED.items():
        for revision, folder in zip(REVISIONS, folders):
            directory = folder / f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86"
            summary = directory / "summary.json"
            if not summary.is_file():
                continue
            receipt = json.loads(summary.read_bytes())
            if receipt.get("profile_mode") != "full":
                continue
            assert receipt["passed"] and receipt["route_sha256"] == expected[1]
            cases[bs] = calculate(directory, revision, bs, expected)
            break
    return dict(columns=["bytes_per_rank", "mean_us", "GBps_per_rank"],
                stages=["rdma_relay", "dense_receive"], cases=cases,
                missing_bs=sorted(EXPECTED.keys() - cases.keys()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(main(Path(args["root"])), separators=(",", ":")))
