"""Inspect a completed distributed attempt and optionally validate saved rounds."""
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
        if "correctness=pass" in line or not re.search(r"fail|error|exception|mismatch|invalid|unsupported|unrecognized|cannot|not found|requires|killed|signal|SIGTERM|SIGKILL|SIGSEGV|timeout|timed out|return code|exit status|deadline|abort|expired|exceed", line, re.I):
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


def inspect(base, number=1, batch=6, suite="T4"):
    out = base / "results"
    attempt = out / "batches-50" / f"batch-{batch:03d}" / f"{suite}-attempt-{number:03d}"
    outcome = json.loads((attempt / "outcome.json").read_text())
    selection = json.loads((attempt / "selection.json").read_text())
    messages = Counter()
    bench = attempt / "bench"
    cluster = suite in {"T6", "T7b", "T8", "T9"}
    if cluster:
        logs = list(bench.glob("batch-*/rank-*/stdout.log"))
        if not logs:
            logs = list(bench.glob(f"{suite}-*/performance/rank-*/stdout.log"))
    else:
        logs = list(bench.glob("batch-*/rank-*.log"))
    if not logs:
        logs = list(bench.glob(f"{suite}-*/rank-*.log"))
    for log in logs:
        messages.update(errors(log))
    native_groups = []
    for commands in sorted(bench.glob("batch-*/commands.json")):
        cases = json.loads(commands.read_text())["case_ids"]
        native_groups.append({"group":commands.parent.name,"first":cases[0],"last":cases[-1],
                              "rank_logs":len(list(commands.parent.glob("rank-*.log")))})
    report = {
        "exit_code": outcome["exit_code"], "killed": outcome["killed"],
        "rank_exit_counts": dict(Counter(outcome["rank_exits"].values())),
        "selected": len(selection), "validated": outcome["validated"],
        "campaign_passed": len(set(json.loads((out / "scheduler.json").read_text())["passed"])),
        "rank_logs": len(logs), "rank_errors": messages.most_common(10), "groups": native_groups,
        "launcher_errors": errors(attempt / "launcher.log"),
    }
    if cluster:
        launches = [*bench.glob("batch-*/launcher.log"), *bench.glob("*/performance/launcher.log")]
        launch_errors = Counter()
        for log in launches:
            launch_errors.update(errors(log))
        report.update(native_launches=len(launches), native_launcher_errors=launch_errors.most_common(10),
                      manifest_written=(bench / "manifest.json").is_file(),
                      cases_with_summary=len(list(bench.glob("*/summary.json"))))
    return report


def main():
    from build import HERE, SESSION
    from connection import connect, execute
    from phase import WATCH

    saved = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    binding = json.loads(saved.read_text(encoding="utf-8"))
    base = json.loads((SESSION / "build.json").read_text())["base"]
    args = json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    number = int(args.get("attempt",1))
    batch = int(args.get("batch",6))
    suite = args.get("suite","T4")
    if suite not in {"T4","T5","T6","T7b","T8","T9"}:
        raise ValueError("expected a distributed suite")
    attempt_args = [base, str(number), str(batch), suite]
    with connect(binding) as jump:
        node = binding["nodes"][0]
        rows = execute(jump, node, ["python3", "-B", "-", "--inspect", *attempt_args],
                       data=Path(__file__).read_bytes(), timeout=90)
        if len(rows) != 1:
            raise ValueError("missing T4 attempt evidence")
        report = json.loads(rows[0])
        if args.get("rank_tails"):
            mode = "--tails-and-excerpts" if args.get("excerpts") else "--tails"
            details = execute(jump, node, ["python3", "-B", "-", mode, *attempt_args],
                              data=(HERE / "t4_peer_exit.py").read_bytes(), timeout=90)
            if len(details) != 1:
                raise ValueError("missing final rank and round evidence")
            report.update(json.loads(details[0]))
        if args.get("recover"):
            recover_code = (HERE/"checkpoint.py").read_bytes() + b"""
import sys
base=Path.cwd()
group=base/'results/batches-50'/f'batch-{int(sys.argv[1]):03d}'
suite=sys.argv[2]
ids=[r['id'] for r in json.loads((group/'cases.json').read_text()) if r['suite']==suite]
hits=recover(base,group,suite,ids)
passed=set(json.loads((base/'results/scheduler.json').read_text())['passed'])
print('T7 '+json.dumps({'saved_cases':sorted(hits),'checked_total':len(passed|set(hits))}))
"""
            check = execute(jump,node,["bash","-c",'cd "$1" && shift && exec python3 -B - "$@"',"tilexr",base,str(batch),suite],
                            data=recover_code, timeout=180)
            if len(check)!=1: raise ValueError("missing checkpoint counts")
            report.update(json.loads(check[0]))
        if "cursor" in args:
            watch = execute(jump,node,["python3","-B","-c",WATCH,base,str(int(args["cursor"])),"0"])
            if len(watch)!=1: raise ValueError("missing journal cursor")
            journal = json.loads(watch[0])
            report.update(cursor=journal["cursor"],last=journal["last"],
                          measured=[e["case"] for e in journal["events"] if e["event"]=="case_measured"])
    print(json.dumps(report,separators=(",",":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inspect"]:
        print("T7 " + json.dumps(inspect(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])))
    else:
        main()
