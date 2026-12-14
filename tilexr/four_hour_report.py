"""Report the existing EP64 campaign every four hours or on a terminal event."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import time


def wait_for_report(base, cursor, seconds, msprof=False):
    results = base / "results"
    if msprof:
        results = results / "msprof-01"
    deadline = time.monotonic() + seconds
    passed = set()
    measured = set()
    interruptions = 0
    terminal = None
    failure = {}
    journal_path = results / "events.jsonl"
    while msprof and not journal_path.exists() and time.monotonic() < deadline:
        time.sleep(2)
    with journal_path.open("rb") as journal:
        for _ in range(cursor):
            if not journal.readline().endswith(b"\n"):
                raise ValueError("cursor exceeds the complete campaign journal")
        while True:
            position = journal.tell()
            line = journal.readline()
            if line.endswith(b"\n"):
                row = json.loads(line)
                cursor += 1
                kind = row["event"]
                if kind == "case_pass":
                    passed.add(row["case"])
                elif kind == "case_measured":
                    measured.add(row["case"])
                elif kind == "killed":
                    interruptions += 1
                evidence = " ".join(str(row.get("error", "")).split()).lower()
                code_error = kind == "killed" and re.search(
                    r"correctness[=: ]+fail|assertionerror|syntaxerror|segmentation fault|"
                    r"(?:result|output|checksum|shape) mismatch", evidence)
                if code_error or kind in {"batch_fail", "phase_complete"} or (
                    kind == "phase_fail" and "BlockingIOError" not in str(row.get("error", ""))
                ):
                    terminal = "code_error" if code_error else kind
                    if kind != "phase_complete":
                        failure = {key: row[key] for key in ("suite", "batch", "rc") if key in row}
                        if code_error:
                            failure["error"] = code_error.group()
                    break
                continue
            journal.seek(position)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(5, remaining))

    state = json.loads((results / "scheduler.json").read_text())
    checked = set(state["passed"])
    revision, binary = (base / "build.ok").read_text().split()
    for path in (results / "batches-50").glob("batch-*/checkpoints/*/recovery.json"):
        record = json.loads(path.read_text())
        if (record["revision"], record["binary_sha256"]) == (revision, binary):
            checked.add(record["case"])
    if terminal == "phase_complete" and (len(checked) != 470 or row.get("passed") != 470):
        raise ValueError("final event and unique checked cases disagree")
    return {
        "reason": terminal or "four_hour_report", "cursor": cursor,
        "checked_total": len(checked), "active_batch": state["active"],
        "passed_by_suite": dict(Counter(case.split("-")[0] for case in checked)),
        "case_pass_events": sorted(passed), "measured_pending": sorted(measured - checked),
        "interruptions": interruptions,
        "failure": failure,
        "cooldown_seconds": max(0, round(state["next_check"] - time.time())),
    }


def main():
    from build import HERE, SESSION
    from connection import connect, execute

    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    endpoint = json.loads(binding.read_text(encoding="utf-8"))
    leader = endpoint["nodes"][0]
    base = json.loads((SESSION / "build.json").read_text())["base"]
    seconds = 4 * 60 * 60
    with connect(endpoint) as jump:
        jump.get_transport().set_keepalive(20)
        if args.get("install_timeout"):
            # An in-flight launch retains its original timeout. Later attempts
            # open the new selector on the shared campaign filesystem.
            install = 'set -eu; cd "$1"; tmp=$(mktemp selected.XXXXXXXX); trap \'rm -f "$tmp"\' EXIT; cat > "$tmp"; mv -f "$tmp" selected.py'
            execute(jump, leader, ["bash", "-c", install, "tilexr", base],
                    data=(HERE / "selected.py").read_bytes())
        rows = execute(jump, leader, ["python3", "-B", "-", "--watch", base,
                                     str(int(args["cursor"])), str(seconds), *(["--msprof"] if args.get("msprof") else [])],
                       data=Path(__file__).read_bytes(), timeout=seconds + 120)
    if len(rows) != 1:
        raise RuntimeError("missing four-hour campaign report")
    print(rows[0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--watch"]:
        report = wait_for_report(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), "--msprof" in sys.argv[5:])
        print("T7 " + json.dumps(report, separators=(",", ":")), flush=True)
    else:
        main()
