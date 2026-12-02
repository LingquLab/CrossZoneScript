"""Compare the saved EP16 BS32 full-profile stages on .188."""
import argparse
import json
from pathlib import Path
import shlex

import benchmark

READ = r'''
import json
from pathlib import Path
import statistics
import struct
import sys

USED = {1000, 1004, 1104, 1105, 1108, 1109, 1141, 1521, 1527, 1531,
        1541, 1542, 1543, 1545, 1547}
OLD = ("77b763748a4fd4b07db0ba2d9341c2fe2623637c", "bs32-full-retry1")
NEW = ("712695e62429433801141fdc14d503aa901b81b9", "bs32-full")
COLUMNS = ["last_relay_drain", "last_receiver_drain", "relay_to_receive_gap",
           "last_count_published", "aiv40_prefix_ready", "last_receiver_watch_start",
           "last_receiver_sync_arrival", "last_sync_arrival", "rank_end",
           "critical_recv_route_begin", "critical_recv_route_end", "critical_recv_watch_start",
           "critical_recv_first_load", "critical_recv_last_load", "critical_recv_payload_loads",
           "critical_recv_watch_to_drain", "aiv0_mirror_publish_end"]
DETAIL_COLUMNS = ["route_read", "encode", "directory", "watch_to_drain", "payload_loads"]


def load_rank(directory, rank, receivers, samples, details, critical):
    path = directory / f"rank{rank}"
    raw = memoryview((path / "events.bin").read_bytes())
    rows = (path / "rounds.jsonl").read_text().splitlines()
    assert len(rows) == 60 and len(raw) % 16 == 0
    for index in range(10, 60):
        row = json.loads(rows[index])
        assert (row["rank"], row["round"], row["bs"], row["profile_mode"], row["verified"]) == (
            rank, index, 32, "full", True)
        assert len(row["event_ranges"]) == len(row["cores"]) == 56
        origin = min(start for start, _ in row["cores"])
        points, loads = [], []
        for core, (offset, count) in enumerate(row["event_ranges"]):
            assert offset % 16 == 0 and count > 0 and 0 <= offset < offset+count*16 <= len(raw)
            marks, payload = {}, []
            for event, cycles in struct.iter_unpack("<QQ", raw[offset:offset+count*16]):
                event &= 65535
                if event == 1141:
                    payload.append((cycles-origin)/1000)
                elif event in USED:
                    marks[event] = (cycles-origin)/1000
            points.append(marks)
            loads.append(payload)
        assert all(1000 in p for p in points)
        assert all(1545 in points[c] and 1004 in points[c] for c in receivers)
        relay_end = max(points[c][1547] for c in range(16,40))
        core = max(receivers, key=lambda c: points[c][1545])
        last = points[core]
        payload = loads[core]
        group = "low" if core < 16 else "high"
        critical[group] = critical.get(group,0)+1
        critical["receiver_last"] += max(points[c][1000] for c in receivers) >= max(
            points[c][1000] for c in range(16,40))
        end_rank = (max(end for _,end in row["cores"])-origin)/1000
        aiv40 = points[40]
        samples.append([relay_end, last[1545], last[1545]-relay_end,
                        max((p[1527] for p in points if 1527 in p),default=None),
                        aiv40.get(1521, aiv40[1004]),
                        max(points[c][1004] for c in receivers),
                        max(points[c][1000] for c in receivers), max(p[1000] for p in points), end_rank,
                        last[1542], last[1543], last[1004], payload[0] if payload else None,
                        payload[-1] if payload else None, len(payload), last[1545]-last[1004],
                        points[0].get(1541) if 0 in receivers else None])
        for c in receivers:
            source = c if c < 16 else c-40
            side = "own" if source == rank else ("opposite" if (source^rank)&2 else "same")
            bank = "low" if c < 16 else "high"
            p = points[c]
            details.setdefault(bank+"_"+side,[]).append([
                p[1543]-p[1542], p[1105]-p[1104], p[1109]-p[1108],
                p[1545]-p[1004], len(loads[c])])
    return len(raw)//16


def stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return [round(statistics.mean(values),3),
            round(statistics.quantiles(values,n=100,method="inclusive")[94],3)]


def inspect(revision, directory_name, receivers):
    root = Path("/root") / f"ubx-ep16-full-{revision[:7]}"
    assert (root / "build-revision").read_text().strip() == revision
    directory = root / directory_name
    summary = json.loads((directory / "summary.json").read_text())
    assert summary["passed"] and summary["stage_details_enabled"] and summary["profile_mode"] == "full"
    assert (summary["ep_size"], summary["bs"], summary["warmup"], summary["measured"]) == (16,32,10,50)
    samples, details, critical = [], {}, {"receiver_last":0}
    event_count = sum(load_rank(directory,rank,receivers,samples,details,critical) for rank in range(16))
    assert len(samples)==800 and event_count==summary["event_count"]
    return dict(revision=revision, route_sha256=summary["route_sha256"], critical=critical,
                rank=[stats(column) for column in zip(*samples)],
                receiver={key: [stats(column) for column in zip(*rows)] for key,rows in sorted(details.items())})


old = inspect(*OLD, range(40,56))
new = inspect(*NEW, [*range(16),*range(40,56)])
assert old["route_sha256"] == new["route_sha256"]
print(json.dumps(dict(stats=["mean","p95"], rank_columns=COLUMNS, receiver_columns=DETAIL_COLUMNS,
                      old=old,new=new), separators=(",",":")))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")) == {}
    output = benchmark.ssh("90.90.93.188", shlex.join(["python3", "-"]),
                           payload=READ.encode(), timeout=80, stage="EP16 BS32 trace comparison")
    print(json.dumps(json.loads(output), separators=(",", ":")))


if __name__ == "__main__":
    main()
