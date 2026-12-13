"""Read the saved evidence for the first distributed T4 attempt in batch six."""
import json
import re
import sys
from collections import Counter
from pathlib import Path


def errors(path):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 32768))
        lines = stream.read().decode("utf-8", "replace").splitlines()
    found = []
    for line in lines:
        if not re.search(r"fail|error|exception|mismatch|invalid|unsupported|unrecognized|cannot|not found|requires|killed|signal|timed out|return code|exit status", line, re.I):
            continue
        if re.search(r"password|secret|token|authorization|private key|https?://", line, re.I):
            continue
        if "returned non-zero exit status" in line:
            line = line[line.rfind("returned non-zero exit status"):]
        if len(line) > 400 or not line.isprintable():
            continue
        line = re.sub(r"(?:\d{1,3}\.){3}\d{1,3}", "<host>", line.strip())
        line = re.sub(r"0x[0-9A-Fa-f]{6,}", "<address>", line)
        if line not in found:
            found.append(line)
    return found[-8:]


def inspect(base):
    out = base / "results"
    attempt = out / "batches-50/batch-006/T4-attempt-001"
    outcome = json.loads((attempt / "outcome.json").read_text())
    selection = json.loads((attempt / "selection.json").read_text())
    messages = Counter()
    bench = attempt / "bench"
    logs = list(bench.glob("batch-*/rank-*.log"))
    if not logs:
        logs = list(bench.glob("T4-*/rank-*.log"))
    for log in logs:
        messages.update(errors(log))
    return {
        "exit_code": outcome["exit_code"], "killed": outcome["killed"],
        "rank_exit_counts": dict(Counter(outcome["rank_exits"].values())),
        "selected": len(selection), "validated": outcome["validated"],
        "campaign_passed": len(set(json.loads((out / "scheduler.json").read_text())["passed"])),
        "rank_logs": len(logs), "rank_errors": messages.most_common(8),
        "launcher_errors": errors(attempt / "launcher.log"),
    }


def main():
    from build import SESSION
    from connection import connect, execute

    saved = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    binding = json.loads(saved.read_text(encoding="utf-8"))
    base = json.loads((SESSION / "build.json").read_text())["base"]
    with connect(binding) as jump:
        rows = execute(jump, binding["nodes"][0], ["python3", "-B", "-", "--inspect", base],
                       data=Path(__file__).read_bytes(), timeout=90)
    if len(rows) != 1:
        raise ValueError("missing T4 attempt evidence")
    print(rows[0])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inspect"]:
        print("T7 " + json.dumps(inspect(Path(sys.argv[2]))))
    else:
        main()
