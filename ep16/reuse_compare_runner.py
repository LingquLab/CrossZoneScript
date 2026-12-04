"""Measure the saved EP16 binary with matched FinalReduce and Gather configurations."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(sys.argv[1])
OUTPUT = ROOT / sys.argv[2]
SAVED = ROOT / "ep16-results-eb34fe3418"
tests = ROOT / "source/tests/moonep_combine_ht"
sys.path[:0] = [str(tests / "perf_suite/common"), str(tests), str(ROOT)]
import cluster_bench as bench
from run_sleepat_bench import bootstrap_port
from run_suite import RANK0


def read(path):
    return json.loads(path.read_text())


def metrics(path, rounds):
    record = read(path / "summary.json")
    with (path / "raw_rounds.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected = {(rank, iteration) for rank in range(16) for iteration in range(rounds)}
    got = {(int(row["rank"]), int(row["round"])) for row in rows}
    if len(rows) != len(expected) or got != expected:
        raise ValueError("missing or duplicate benchmark rows")
    return {metric: [round(record[metric][key], 3) for key in ("median","p95")]
            for metric in ("operator_us","acl_us")}


def status():
    if not OUTPUT.is_dir():
        print(json.dumps({"stage":"output_missing","output":str(OUTPUT)}))
        return
    report = read(OUTPUT / "run.json")
    completed = {}
    for case in report["cases"]:
        path = OUTPUT / case["id"]
        if (path / "summary.json").is_file():
            completed[case["id"]] = metrics(path, report["rounds"])
    print(json.dumps({"output":str(OUTPUT),"completed":completed,"planned":[c["id"] for c in report["cases"]]}))


def check_idle(args, directory):
    command = bench.mpi_command(args, 1, 2) + ["--idle-worker", *map(str, args.devices)]
    deadline = time.monotonic() + 120
    with (directory / "npu-idle.log").open("w", encoding="utf-8") as log:
        while True:
            proc = subprocess.run(command, capture_output=True, text=True, timeout=35)
            log.write(proc.stdout + proc.stderr)
            states = [line.split()[1:] for line in proc.stdout.splitlines() if line.startswith("EP16_NPU ")]
            if proc.returncode or len(states) != 2 or {entry[0] for entry in states if entry} != set(expected_hosts):
                raise RuntimeError("EP16 NPU occupancy probe indeterminate")
            if all(len(entry) == 1 for entry in states):
                return
            if time.monotonic() >= deadline:
                raise RuntimeError("EP16 NPU devices still busy")
            time.sleep(5)


if sys.argv[3] == "status":
    status()
    sys.exit()

previous = read(SAVED / "manifest.json")
assert previous["commit"] == sys.argv[4] and previous["shape"]["world"] == 16
expected_hosts = previous["hosts"]
binary = ROOT / "build/src/moonep/combine_ht/tilexr_combine_ht_test"
routes = ROOT / "routes.u8"
assert bench.digest(binary) == previous["binary_sha256"] and bench.digest(routes) == previous["routes_sha256"]
original = {case["id"]:case for case in previous["cases"]}
old_metrics = {name:metrics(SAVED / name, previous["rounds"]) for name in sorted(original)
               if (SAVED / name / "summary.json").is_file()}
if sys.argv[3] == "baseline":
    print(json.dumps({"saved_cases":old_metrics,"revision":previous["commit"]}))
    sys.exit()

def make_case(chunk, mode, local_first=1, splits=1):
    source_chunk = 2048 if chunk == 1024 else chunk
    base = original[f"EP16-chunk{source_chunk}-{mode}"]
    cfg = {**base["config"], "chunk": chunk, "splits": splits, "local_source_first": local_first}
    case_id = f"EP16-chunk{chunk}-{mode}"
    if not local_first:
        case_id += "-merged"
    if splits != 1:
        case_id += f"-splits{splits}"
    physical_chunks = (previous["shape"]["tokens"] + chunk - 1) // chunk + splits - 1
    return dict(base, id=case_id, config=cfg, physical_chunks=physical_chunks)


if sys.argv[3] == "tune":
    cases = [
        make_case(512, "reuse"),
        make_case(1024, "reuse"),
        make_case(1024, "pipeline"),
        make_case(2048, "reuse", splits=2),
    ]
else:
    cases = [make_case(chunk, mode, local_first) for chunk in (2048, 4096)
             for mode, local_first in (("reuse", 1), ("pipeline", 1), ("reuse", 0))]

OUTPUT.mkdir()
rounds, warmup = previous["rounds"], previous["warmup"]
bench.write_json(OUTPUT / "run.json", {"cases":cases,"shape":previous["shape"],
                "rounds":rounds,"warmup":warmup,"commit":previous["commit"],
                "routes_sha256":previous["routes_sha256"],"binary_sha256":previous["binary_sha256"]})
shutil.copyfile(SAVED / "custom_order.u8", OUTPUT / "custom_order.u8")
args = SimpleNamespace(output=OUTPUT,binary=binary,profile_binary=None,msprof=None,devices=list(range(8)),
                       domain=0,comm_id=f"{RANK0}:{bootstrap_port()}",routes=routes,
                       dispatch_ep=16,warmup=warmup,rounds=rounds,
                       mpirun=str(ROOT / "hydra_launch.py"),hostfile=ROOT / "ep16.hostfile",
                       mpi_arg=[],timeout=440,point="EP16",cycles_per_us=previous["cycles_per_us"])
bench.check_cluster_idle = check_idle
for case in cases:
    case_dir = OUTPUT / case["id"]
    case_dir.mkdir()
    try:
        summary, hosts = bench.launch(args, case_dir, case)
        if hosts != expected_hosts:
            raise ValueError("EP16 host placement changed")
        bench.write_json(case_dir / "summary.json", summary)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps({"stage":"case_failed","case":case["id"],"error":type(error).__name__,"detail":str(error)[:360],
                          "output":str(OUTPUT)}))
        sys.exit(1)
status()
print(json.dumps({"saved_cases":old_metrics,"ranks":16,"rounds":rounds,"warmup":warmup,"correctness":"pass"}))
