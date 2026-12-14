"""Read the batch journal and output timestamps to check the live validation pipeline."""
import json
from pathlib import Path
import sys
import time


def inspect(root):
    journal = root / "events.jsonl"
    with journal.open("rb") as stream:
        events = [json.loads(line) for line in stream if line.endswith(b"\n")]
    switch = next(i for i,row in enumerate(events) if row["event"] == "pipeline_started")
    passed = {row["case"]: i for i,row in enumerate(events) if row["event"] == "case_pass"}
    starts = [(i, Path(row["attempt"])) for i,row in enumerate(events[switch:],switch) if row["event"] == "started"]
    overlaps = []
    pairs = 0
    for (i, prior), (j, following) in zip(starts, starts[1:]):
        if prior.parent != following.parent or any(e["event"] in {"devices_released","batch_acquired"}
                                                   for e in events[i+1:j]):
            continue
        a, = json.loads((prior / "selection.json").read_text())
        b, = json.loads((following / "selection.json").read_text())
        if a == b or not (prior / "device-complete").exists():
            continue
        pairs += 1
        if passed.get(a, len(events)) < j:
            continue
        observation = {"validating_case": a, "following_case": b,
                       "next_started_before_prior_pass": True}
        # A native CSV write within the previous case's validation window
        # proves the next profiler was already emitting device measurements.
        begin = (prior / "device-complete").stat().st_mtime_ns
        end_file = prior / "bench" / a / "raw_rounds.csv"
        end = end_file.stat().st_mtime_ns if end_file.is_file() else None
        samples = (following / "bench" / b).rglob("op_summary*.csv")
        marks = [p.stat().st_mtime_ns for p in samples]
        observation["next_export_during_prior_parse"] = (any(begin <= t <= end for t in marks)
                                                           if end is not None and marks else None)
        overlaps.append(observation)
    return {"verified": len(passed), "new_attempts": len(starts), "adjacent_pairs": pairs,
            "started_before_prior_pass_count":len(overlaps), "examples":overlaps[-2:],
            "acquisitions":sum(r["event"]=="batch_acquired" for r in events[switch:]),
            "releases":sum(r["event"]=="devices_released" for r in events[switch:]),
            "last_event":events[-1]["event"]}


def main():
    from build import SESSION
    from connection import connect,execute
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    request = json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    seconds = max(1,min(14400,int(request.get("seconds",900))))
    endpoint = json.loads(binding.read_text(encoding="utf-8"))
    base = json.loads((SESSION/"build.json").read_text())["base"]
    with connect(endpoint) as jump:
        jump.get_transport().set_keepalive(20)
        rows = execute(jump,endpoint["nodes"][0],["python3","-B","-","--observe",base,str(seconds)],
                       data=Path(__file__).read_bytes(),timeout=seconds+80)
    if len(rows) != 1:
        raise RuntimeError("missing pipeline observation")
    print(rows[0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--observe"]:
        root = Path(sys.argv[2])/"results/msprof-01"
        deadline = time.monotonic()+int(sys.argv[3])
        while True:
            result = inspect(root)
            if (result["examples"] or result["adjacent_pairs"] >= 2 or time.monotonic() >= deadline
                or result["last_event"] in {"batch_fail", "phase_fail", "phase_complete"}):
                print("T7 "+json.dumps(result,separators=(",",":")),flush=True)
                break
            time.sleep(5)
    else:
        main()
