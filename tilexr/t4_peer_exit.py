"""Locate the first missing round and correlate T4 native exits with kernel records."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shutil
import subprocess
import sys


def rank_tails(base, attempt, batch=6, suite="T4"):
    folder = base / "results/batches-50" / f"batch-{batch:03d}" / f"{suite}-attempt-{attempt:03d}"
    finished = next(e["unix"] for line in (base / "results/events.jsonl").read_text().splitlines()
                    for e in [json.loads(line)] if e.get("path") == str(folder) and e["event"] in {"batch_fail", "killed"})
    source = base / "src/tests/moonep_combine_ht"
    labels = set()
    for name in ("integration.cpp", "pipeline_integration.h"):
        labels.update(re.findall(r'"([a-zA-Z][a-zA-Z0-9 -]{2,90})"', (source / name).read_text()))
    cases = set(json.loads((folder / "selection.json").read_text()))
    last_pass = Counter()
    errors = {}
    bench = folder / "bench"
    logs = list(bench.glob("batch-*/rank-*.log"))
    if suite in {"T6", "T7b", "T8", "T9"}:
        logs = list(bench.glob("batch-*/rank-*/stdout.log")) or list(bench.glob("*/performance/rank-*/stdout.log"))
    for log in sorted(logs):
        rank_name = log.parent.name if log.name == "stdout.log" else log.stem
        rank = int(rank_name.split("-")[-1])
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 32768))
            lines = stream.read().decode("utf-8", "replace").splitlines()
        last = "no complete round in tail"
        for line in lines:
            if line.startswith("world=64 ") and "correctness=pass" in line:
                fields = dict(v.split("=", 1) for v in line.split() if "=" in v)
                if fields.get("case_id") in cases and fields.get("round", "").isdigit():
                    last = fields["case_id"] + "/round-" + fields["round"]
            elif line.strip() in labels:
                errors.setdefault(line.strip(), set()).add(rank)
            elif match := re.fullmatch(r"([\w -]{2,90}) returned (-?\d+)", line.strip()):
                errors.setdefault(match[0], set()).add(rank)
        last_pass[last] += 1
    launcher = (folder / "launcher.log").read_text(errors="replace")
    signals = re.findall(r"\b(?:SIG(?:KILL|TERM|SEGV|ABRT)|(?:EXIT CODE|KILLED BY SIGNAL)\s*[:=]?\s*\d+)", launcher, re.I)
    return {"failure_unix":finished, "last_round_counts":dict(last_pass),
            "native_errors":{key:sorted(ranks) for key,ranks in errors.items()},
            "mpi_exit_evidence":sorted(set(signals))[:8]}


def kernel_records(end):
    if not shutil.which("journalctl"):
        return {"status":"unavailable"}
    lookup = subprocess.run(["journalctl","-k","--since","@"+str(end-30),"--until","@"+str(end+10),
                             "--no-pager","-o","cat","--grep","tilexr_combine_h","-n","100"],
                            capture_output=True,text=True,timeout=20)
    if lookup.returncode not in (0,1) or lookup.stderr.strip():
        return {"status":"query_failed"}
    lines = [line.lower() for line in lookup.stdout.splitlines() if "tilexr_combine_h" in line.lower()]
    return {"status":"queried", "binary_name_matches":len(lines),
            "oom_kill":sum(bool(re.search(r"killed process \d+ \(tilexr_combine_h|oom-kill.*task=tilexr_combine_h",l)) for l in lines),
            "segfault":sum("segfault" in l for l in lines)}


def main():
    from build import SESSION
    from connection import connect, execute

    binding = json.loads(Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json").read_text(encoding="utf-8"))
    base = json.loads((SESSION / "build.json").read_text())["base"]
    args = json.loads(Path(sys.argv[sys.argv.index("--args-file")+1]).read_text(encoding="utf-8"))
    nodes = binding["nodes"]
    with connect(binding) as jump:
        def read(node, mode, *params):
            rows = execute(jump,node,["python3","-B","-",mode,*params],data=Path(__file__).read_bytes(),timeout=45)
            if len(rows)!=1: raise RuntimeError("missing T4 diagnostic record")
            return json.loads(rows[0])
        suite = args.get("suite","T4")
        if suite not in {"T4","T5"}: raise ValueError("expected an inter-send suite")
        result = read(nodes[0],"--tails",base,str(int(args["attempt"])),str(int(args.get("batch",6))),suite)
        with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
            result["kernel_by_host_index"] = list(pool.map(lambda n: read(n,"--kernel",str(result["failure_unix"])),nodes))
    print(json.dumps(result,separators=(",",":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--tails"]:
        print("T7 " + json.dumps(rank_tails(Path(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]),sys.argv[5])))
    elif sys.argv[1:2] == ["--kernel"]:
        print("T7 " + json.dumps(kernel_records(int(sys.argv[2]))))
    else:
        main()
