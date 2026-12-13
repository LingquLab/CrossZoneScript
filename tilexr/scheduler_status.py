"""Read the scheduler lock and persisted case state on the campaign leader."""
import json
import os
from pathlib import Path
import sys
import time


def inspect_scheduler(base):
    results = base / "results"
    lock_stat = (results / "scheduler.lock").stat()
    lock_key = (os.major(lock_stat.st_dev), os.minor(lock_stat.st_dev), lock_stat.st_ino)
    owners = []
    for line in Path("/proc/locks").read_text().splitlines():
        fields = line.split()
        if len(fields) < 8 or fields[1] == "->" or fields[3] != "WRITE":
            continue
        major, minor, inode = fields[5].split(":")
        if (int(major, 16), int(minor, 16), int(inode)) != lock_key:
            continue
        proc = Path("/proc") / fields[4]
        try:
            arguments = (proc / "cmdline").read_bytes().split(b"\0")
            run_matches = (proc / "cwd").resolve(strict=True) == base.resolve()
            script_matches = any(arg in (b"campaign.py", os.fsencode(base / "campaign.py")) for arg in arguments)
            state = next(line.split()[1] for line in (proc / "status").read_text().splitlines()
                         if line.startswith("State:"))
            owners.append({"campaign":run_matches and script_matches, "process_state":state})
        except (FileNotFoundError, PermissionError):
            owners.append({"campaign":None})
    state = json.loads((results / "scheduler.json").read_text())
    series = results / "batches-50"
    plan = json.loads((series / "plan.json").read_text())
    checked = set(state["passed"])
    revision, digest = (base / "build.ok").read_text().split()
    for marker in series.glob("batch-*/checkpoints/*/recovery.json"):
        receipt = json.loads(marker.read_text())
        if (receipt["revision"], receipt["binary_sha256"]) == (revision, digest):
            checked.add(receipt["case"])
    journal = (results / "events.jsonl").read_text().splitlines()
    events = [json.loads(line) for line in journal if line.strip().endswith("}")]
    last = events[-1]
    last_run = next((row for row in reversed(events) if row["event"] in
                     {"started","case_measured","case_pass","killed","batch_pass","waiting_idle","phase_complete"}), {})
    return {"lock_owners":owners, "ledger_passed":len(set(state["passed"])), "checked_total":len(checked),
            "active_batch":state["active"], "next_unverified":next((r["id"] for batch in plan for r in batch
                                                                    if r["id"] not in checked), None),
            "cooldown_seconds":max(0, round(state["next_check"]-time.time())), "journal_lines":len(journal),
            "last_event":last["event"], "lock_error_logged":last["event"]=="phase_fail" and
            "BlockingIOError" in last.get("error",""), "last_run_event":
            {key:last_run[key] for key in ("event","unix","suite","batch","case","passed") if key in last_run}}


def main():
    from build import SESSION
    from connection import connect, execute

    saved = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    binding = json.loads(saved.read_text(encoding="utf-8"))
    base = json.loads((SESSION / "build.json").read_text())["base"]
    with connect(binding) as jump:
        rows = execute(jump,binding["nodes"][0],["python3","-B","-","--inspect",base],
                       data=Path(__file__).read_bytes(),timeout=45)
    if len(rows) != 1:
        raise ValueError("missing scheduler status")
    print(rows[0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inspect"]:
        print("T7 " + json.dumps(inspect_scheduler(Path(sys.argv[2])),separators=(",",":")))
    else:
        main()
