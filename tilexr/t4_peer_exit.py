"""Locate the first missing round and correlate T4 native exits with kernel records."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shutil
import subprocess
import sys


def read_tail(path, limit=32768):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - limit))
        return stream.read().decode("utf-8", "replace")


def diagnostic_labels(text):
    pattern = (r"\b(?:Terminated|Killed|bad termination|timed out|connection reset by peer|"
               r"resource temporarily unavailable|no space left on device|cannot allocate memory|"
               r"out of memory|segmentation fault|bus error|application called MPI_Abort|"
               r"assertion failed|clock deadline allgather returned -?\d+|"
               r"ValueError|RuntimeError|FileNotFoundError|OSError|TimeoutExpired|CalledProcessError)\b")
    return sorted({m.lower() for m in re.findall(pattern, text, re.I)})


def launcher_summary(path):
    tail = read_tail(path)
    exits = re.findall(r"\b(?:SIG(?:KILL|TERM|SEGV|ABRT|BUS|ILL)|"
                       r"(?:exit(?:ed with)? (?:code|status)|signal|returned non-zero exit status)"
                       r"\s*[:=]?\s*-?\d+)\b", tail, re.I)
    return {"bytes": path.stat().st_size, "exit_evidence": sorted(set(exits))[:12],
            "diagnostics": diagnostic_labels(tail)}


def attempt_excerpt(base, attempt, batch, suite):
    folder = base / "results/batches-50" / f"batch-{batch:03d}" / f"{suite}-attempt-{attempt:03d}"
    bench = folder / "bench"
    config = json.loads((base / "placement.json").read_text())
    hosts = sorted(set(config["nodes"] + config["names"]), key=len, reverse=True)

    def lines(path):
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 8192))
            raw = stream.read()
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
        excerpts = []
        for line in raw.decode(encoding, errors="replace").splitlines():
            if "correctness=pass" in line or re.search(
                r"password|passwd|secret|authorization|bearer\s|private key|credential|token\s*[:=]|://",
                line, re.I
            ):
                continue
            line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
            line = " ".join(line.split())
            if not line or not line.isprintable() or not any(c.isalnum() for c in line):
                continue
            for host in hosts:
                line = re.sub(r"(?<![\w.-])" + re.escape(host) + r"(?![\w.-])", "<host>", line, flags=re.I)
            line = re.sub(r"(?:\d{1,3}\.){3}\d{1,3}", "<host>", line)
            line = re.sub(r"0x[0-9a-fA-F]{6,}", "<addr>", line)
            line = re.sub(r"(?<!\w)/(?:[\w.-]+/)*([\w.-]+)", r"<path>/\1", line)
            if len(line) > 240:
                line = line[:90] + " ... " + line[-145:]
            excerpts.append(line)
        return excerpts[-8:]

    nested = sorted([*bench.glob("batch-*/launcher.log"), *bench.glob("*/performance/launcher.log")],
                    key=lambda path: path.stat().st_mtime)
    ranks = list(bench.glob("batch-*/rank-*/stdout.log")) or list(bench.glob("*/performance/rank-*/stdout.log"))
    endings = Counter()
    samples = {}
    for path in sorted(ranks):
        rank = int(path.parent.name.split("-")[-1])
        excerpt = lines(path)
        if excerpt:
            message = re.sub(r"(?i)\brank\s*[:= ]\s*\d+", "rank=<n>", excerpt[-1])
            endings[message] += 1
            if rank % 8 == 0:
                samples[rank] = excerpt[-3:]
    return {"attempt": attempt, "launcher": lines(folder / "launcher.log"),
            "native_launcher": [lines(path) for path in nested[-2:]], "rank_samples": samples,
            "rank_endings": endings.most_common(12)}


def rank_tails(base, attempt, batch=6, suite="T4"):
    folder = base / "results/batches-50" / f"batch-{batch:03d}" / f"{suite}-attempt-{attempt:03d}"
    journal = [json.loads(line) for line in (base / "results/events.jsonl").read_text().splitlines()
               if line.rstrip().endswith("}")]
    finished = next(e["unix"] for e in journal if e.get("path") == str(folder) and e["event"] in {"batch_fail", "killed"})
    started = next((e["unix"] for e in journal if e.get("attempt") == str(folder) and e["event"] == "started"), None)
    source = base / "src/tests/moonep_combine_ht"
    labels = set()
    for name in ("integration.cpp", "pipeline_integration.h"):
        labels.update(re.findall(r'"([a-zA-Z][a-zA-Z0-9 -]{2,90})"', (source / name).read_text()))
    clock = base / "src/tools/unitest/worker/alignment.cpp"
    if clock.is_file():
        labels.update(re.findall(r'"([a-zA-Z][a-zA-Z0-9 -]{2,100})"', clock.read_text()))
    cases = set(json.loads((folder / "selection.json").read_text()))
    last_pass = Counter()
    errors = {}
    bench = folder / "bench"
    logs = list(bench.glob("batch-*/rank-*.log"))
    if suite in {"T6", "T7b", "T8", "T9"}:
        logs = list(bench.glob("batch-*/rank-*/stdout.log")) or list(bench.glob("*/performance/rank-*/stdout.log"))
    empty = 0
    last_messages = Counter()
    for log in sorted(logs):
        rank_name = log.parent.name if log.name == "stdout.log" else log.stem
        rank = int(rank_name.split("-")[-1])
        lines = read_tail(log).splitlines()
        if not lines:
            empty += 1
        elif "correctness=pass" not in lines[-1]:
            last_messages.update(diagnostic_labels(lines[-1]))
        last = "no complete round in tail"
        for line in lines:
            if line.startswith("world=64 ") and "correctness=pass" in line:
                fields = dict(v.split("=", 1) for v in line.split() if "=" in v)
                cid = fields.get("case_id")
                if not cid and log.parent.parent.name == "performance":
                    cid = log.parent.parent.parent.name
                if cid in cases and fields.get("round", "").isdigit():
                    last = cid + "/round-" + fields["round"]
            elif line.strip() in labels:
                errors.setdefault(line.strip(), set()).add(rank)
            elif match := re.fullmatch(r"([\w -]{2,90}) returned (-?\d+)", line.strip()):
                errors.setdefault(match[0], set()).add(rank)
        last_pass[last] += 1
    primary = launcher_summary(folder / "launcher.log")
    nested = sorted([*bench.glob("batch-*/launcher.log"), *bench.glob("*/performance/launcher.log")],
                    key=lambda p: p.stat().st_mtime)
    first_case = None
    captures = {}
    if nested:
        metadata = nested[-1].with_name("meta.json")
        if metadata.is_file():
            run = json.loads(metadata.read_text())
            first = run["cases"][0]["case"] if run.get("cases") else run.get("case", {})
            if first.get("id") in cases:
                first_case = first["id"]
                counts = Counter()
                for path in (bench / first_case / "performance").glob("rank-*"):
                    counts[len(list(path.glob("capture.*.records")))] += 1
                captures = dict(counts)
    return {"failure_unix":finished, "started_unix":started, "last_round_counts":dict(last_pass),
            "last_launch_first_case":first_case, "first_case_capture_counts":captures,
            "native_errors":{key:sorted(ranks) for key,ranks in errors.items()},
            "empty_rank_logs":empty, "rank_last_messages":last_messages.most_common(6),
            "mpi_exit_evidence":primary["exit_evidence"], "launcher":primary,
            "last_native_launchers":[launcher_summary(path) for path in nested[-2:]]}


def kernel_records(end, start=None):
    if not shutil.which("journalctl"):
        return {"status":"unavailable"}
    lookup = subprocess.run(["journalctl","-k","--since","@"+str(start-5 if start else end-30),"--until","@"+str(end+10),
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
        if suite not in {"T4","T5","T6","T7b","T8","T9"}: raise ValueError("expected a distributed suite")
        if args.get("excerpts"):
            attempt = int(args["attempt"])
            report = read(nodes[0], "--excerpt", base, str(attempt), str(int(args["batch"])), suite)
            print(json.dumps(report, separators=(",", ":")))
            return
        result = read(nodes[0],"--tails",base,str(int(args["attempt"])),str(int(args.get("batch",6))),suite)
        with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
            times = [str(result["failure_unix"])]
            if result["started_unix"] is not None:
                times.append(str(result["started_unix"]))
            result["kernel_by_host_index"] = list(pool.map(lambda n: read(n,"--kernel",*times),nodes))
    print(json.dumps(result,separators=(",",":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--excerpt"]:
        print("T7 " + json.dumps(attempt_excerpt(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])))
    elif sys.argv[1:2] == ["--tails-and-excerpts"]:
        args = (Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
        report = rank_tails(*args)
        report["excerpts"] = attempt_excerpt(*args)
        print("T7 " + json.dumps(report))
    elif sys.argv[1:2] == ["--tails"]:
        print("T7 " + json.dumps(rank_tails(Path(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]),sys.argv[5])))
    elif sys.argv[1:2] == ["--kernel"]:
        print("T7 " + json.dumps(kernel_records(*map(int, sys.argv[2:]))))
    else:
        main()
