"""Compare the two receiving lanes within each BS64 core group from saved R16 timers."""
import csv
import gzip
import json
import shlex
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

RUN = "native-aiv0-a4046f5-r16"
CANDIDATE = "a4046f56ed0f655555843d243a0d0634b031f1e4"
LABELS = ("historical-native-mte", "aiv0-native-mte")


def per_rank(path, rank):
    groups = defaultdict(lambda: defaultdict(list))
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["rank"]) == rank
            tag, lane = row["family"], row["lane"]
            if tag in ("AIV_FINAL_REDUCE_POLL", "AIV_REDUCE_ISSUE", "AIV_COMBINE_BLOCK", "AIV_SHARED_GMM2_WAIT"):
                groups[int(row["core"])][tag, lane].append(int(row["end_cycle"]))
    assert set(groups) == set(range(32))
    result = []
    for core, events in groups.items():
        ends = [max(events["AIV_FINAL_REDUCE_POLL", lane]) for lane in ("AIV0", "AIV1")]
        send = events["AIV_COMBINE_BLOCK", "AIV1"]
        credit = events["AIV_SHARED_GMM2_WAIT", "AIV1"]
        issues = [len(events["AIV_REDUCE_ISSUE", lane]) for lane in ("AIV0", "AIV1")]
        result.append(dict(rank=rank, core=core, issues=issues, aiv0_minus_aiv1_end=ends[0] - ends[1],
                           send_end_to_last_poll_end=max(ends) - max(send) if send else None,
                           credit_end_to_last_poll_end=max(ends) - max(credit) if credit else None))
    return result


def scan(node, labels):
    out = {}
    for label in labels:
        directory = Path("/tmp/dg-" + RUN + "-timers") / ("timer-" + label)
        case, = directory.glob("case*_bs64_shared1")
        out[label] = []
        for rank in range(node * 8, node * 8 + 8):
            path = case / f"rank{rank:04d}_timer.csv.gz"
            out[label].extend(per_rank(path if path.is_file() else path.with_suffix(""), rank))
    return out


def summarize(rows, expected):
    assert len({(r["rank"], r["core"]) for r in rows}) == len(rows) == 2048
    intervals = {}
    for key in ("aiv0_minus_aiv1_end", "send_end_to_last_poll_end", "credit_end_to_last_poll_end"):
        values = [r[key] for r in rows if r[key] is not None]
        if values:
            intervals[key] = dict(groups=len(values), median_us=round(statistics.median(values) / 1000, 3))
    return dict(intervals=intervals, aiv0_ends_later=sum(r["aiv0_minus_aiv1_end"] > 0 for r in rows),
                below_expected=[sum(r["issues"][i] < expected[i] for r in rows) for i in (0, 1)],
                attempts=[sum(r["issues"][i] for r in rows) for i in (0, 1)],
                excess_attempts=[sum(max(0, r["issues"][i] - expected[i]) for r in rows) for i in (0, 1)])


def main():
    import resume
    from native_screen_checkpoint import snapshot
    assert resume.cfg["run"] == RUN and resume.cfg["candidate"] == CANDIDATE
    timers = resume.root / (RUN + "-timers") / "state.json"
    receipt = Path(sys.argv[sys.argv.index("--args-file") + 1]).parent.parents[2] / "ep64-native-aiv0-a4046f5-r16" / "1/execution/execution.json"
    deadline = time.monotonic() + 900
    while True:
        status = json.loads(receipt.read_text(encoding="utf-8-sig"))["status"]
        state = json.loads(timers.read_text(encoding="utf-8-sig")) if timers.exists() else {}
        if state:
            assert state["candidate"] == CANDIDATE and state["base"] == resume.cfg["base"]
        ready = [label for label in LABELS if "64" in state.get("timer", {}).get(label, {})]
        if len(ready) == 2 or status not in ("STARTING", "RUNNING") or time.monotonic() >= deadline:
            break
        time.sleep(10)
    result = dict(screen=snapshot(resume.root), execution_status=status, timer_stage=state.get("stage"), paired=len(ready) == 2)
    if ready:
        script = Path(__file__).read_text(encoding="utf-8")
        def read(i):
            command = shlex.join([resume.cfg["python"], "-c", script, "--node", str(i), json.dumps(ready)])
            rc, output = resume.run_node(i, resume.docker(command), 150)
            if rc:
                raise RuntimeError(f"R16 timer read failed on node {i} with rc {rc}")
            return json.loads(output.strip().splitlines()[-1])
        resume.client = resume.connect()
        try:
            nodes = resume.many(read)
        finally:
            resume.client.close()
        rows = {label: [r for node in nodes for r in node[label]] for label in ready}
        result["same_core_groups"] = {label: summarize(rows[label], (1, 1) if label == LABELS[0] else (2, 0))
                                      for label in ready}
        if result["paired"]:
            parent, changed = [{(r["rank"], r["core"]): r for r in rows[label]} for label in LABELS]
            assert parent.keys() == changed.keys()
            deltas = {}
            for key in ("send_end_to_last_poll_end", "credit_end_to_last_poll_end", "aiv0_minus_aiv1_end"):
                diff = [changed[k][key] - r[key] for k, r in parent.items()
                        if r[key] is not None and changed[k][key] is not None]
                if diff:
                    deltas[key] = dict(groups=len(diff), median_us=round(statistics.median(diff) / 1000, 3))
            result["candidate_minus_parent"] = deltas
        result["fleet"] = {label: state["timer"][label]["64"]["fleet"] for label in ready}
    print(json.dumps(result))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--node"]:
        print(json.dumps(scan(int(sys.argv[2]), json.loads(sys.argv[3])), separators=(",", ":")))
    else:
        main()
