#!/usr/bin/env python3
"""Run the EP16 matrix on rank 0 and summarize verified profiling evidence."""

import csv
import json
from pathlib import Path
import re
import socket
import statistics
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source"
RANK0 = "141.62.19.18"
SET_ENV = "/usr/local/Ascend/cann-9.2.0/set_env.sh"
REVISION = "a0e240c6ce3c9e5fd05defa3fc2b5bde5b21a9d6"
BENCHMARK = SOURCE / "tests/moonep_combine_ht/perf_suite/EP16/run.py"


def decode(path):
    return json.loads(path.read_text())


def summarize(directory):
    manifest = decode(directory / "manifest.json")
    summaries = {}
    for case in manifest["cases"]:
        case_id = case["id"]
        case_dir = directory / case_id
        data = decode(case_dir / "summary.json")
        with (case_dir / "raw_rounds.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        by_round = [
            max(float(row["kernel_us"]) for row in rows if int(row["round"]) == iteration)
            for iteration in range(20)
        ]
        expected = {(rank, iteration) for rank in range(16) for iteration in range(20)}
        observed = {(int(row["rank"]), int(row["round"])) for row in rows}
        if len(rows) != len(expected) or observed != expected or any(value <= 0 for value in by_round):
            raise ValueError(f"missing msprof data: {case_id}")
        summaries[case_id] = {
            "operator_median_us": data["operator_us"]["median"],
            "msprof_median_us": statistics.median(by_round),
            "msprof_slowest_rank_us_by_round": by_round,
            "rank_samples": len(rows),
        }
    profiles = manifest["representative_cases"]
    for case_id in profiles.values():
        profile = directory / case_id / "profile_typical"
        if len(list(profile.glob("rank-*/*.records"))) != 16:
            raise ValueError(f"incomplete detailed capture: {case_id}")
        for name in ("decoded_events.csv", "phase_metrics.json", f"{case_id}.perfetto.json"):
            if (profile / name).stat().st_size == 0:
                raise ValueError(f"empty detailed profile: {name}")
    if len(summaries) != 6 or len(set(profiles.values())) != 3:
        raise ValueError("the full suite requires six passing cases and three distinct profiles")
    print(json.dumps({"revision": REVISION, "output": str(directory), "summary": summaries, "profiles": profiles}))


def failure(directory, log, status):
    pattern = re.compile(
        r"Error|error|failed|507035|EH9999|EZ9999|status=|not found|timed out|failed to|expected ",
        re.IGNORECASE,
    )
    evidence = []
    for path in [log, *sorted(directory.glob("*/*/launcher.log")), *sorted(directory.glob("*/*/rank-*/stdout.log"))]:
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 50000))
            lines = stream.read(50000).decode(errors="replace").splitlines()
        matches = [re.sub(r"[\x00-\x1f\x7f]", " ", line)[:260] for line in lines if pattern.search(line)]
        if matches:
            evidence.append({"log": str(path.relative_to(ROOT)), "errors": matches[-2:]})
        if len(evidence) == 4:
            break
    print(json.dumps({"stage": "benchmark", "exit": status, "output": str(directory), "evidence": evidence},
                     ensure_ascii=True, separators=(",", ":")), file=sys.stderr)


def main(routes=None):
    revision = (ROOT / "revision.txt").read_text()
    if revision != REVISION:
        raise ValueError("deployed revision mismatch")
    with socket.socket() as listener:
        listener.bind((RANK0, 0))
        port = listener.getsockname()[1]
    identifier = uuid.uuid4().hex[:10]
    output = ROOT / f"ep16-results-{identifier}"
    log = ROOT / f"ep16-results-{identifier}.log"
    hostfile = ROOT / "ep16.hostfile"
    command = [
        sys.executable, str(BENCHMARK), "--binary", str(ROOT / "build/src/moonep/combine_ht/tilexr_combine_ht_test"),
        "--hostfile", str(hostfile), "--comm-id", f"{RANK0}:{port}", "--domain", "0", "--git-revision", REVISION,
        "--cann-version", "9.2.0", "--driver-version", "26.2.0.b021", "--cycles-per-us", "1000",
        "--output", str(output), "--warmup", "5", "--rounds", "20", "--timeout", "720",
        "--mpirun", str(ROOT / "hydra_launch.py"), "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof",
    ]
    if routes is not None:
        command.extend(("--routes", str(routes)))
    with log.open("wb") as stream:
        stage = subprocess.run([sys.executable, str(ROOT / "hydra_launch.py"), "--verify"],
                               stdout=stream, stderr=subprocess.STDOUT, timeout=75)
        if stage.returncode:
            failure(output, log, stage.returncode)
            return 1
        script = 'source "$1" && shift && exec "$@"'
        proc = subprocess.run(["bash", "-c", script, "--", SET_ENV, *command], stdout=stream, stderr=subprocess.STDOUT)
    if proc.returncode:
        failure(output, log, proc.returncode)
        return 1
    summarize(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
