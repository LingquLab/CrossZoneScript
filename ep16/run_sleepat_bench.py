#!/usr/bin/env python3
"""Run the aligned EP16 matrix with the saved baseline inputs."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import uuid

import run_suite

ROOT = Path(__file__).resolve().parent
REVISION = "24ef327cc291324c736ecff129b110486c7bc0e6"
BASELINE = Path("/var/tmp/tilexr-ep16-1fe52041/ep16-deploy-c2f5bbe4e6/ep16-recovery-b0b974467f")


def bootstrap_port():
    for _ in range(32):
        with socket.socket() as data, socket.socket() as clock:
            data.bind((run_suite.RANK0, 0))
            port = data.getsockname()[1]
            if port == 65535:
                continue
            try:
                clock.bind((run_suite.RANK0, port + 1))
            except OSError:
                continue
            return port
    raise RuntimeError("no adjacent EP16 bootstrap ports found")


def main():
    if (ROOT / "revision.txt").read_text().strip() != REVISION:
        raise ValueError("wrong EP16 source revision")
    previous = run_suite.decode(BASELINE / "manifest.json")
    if previous["commit"] != "a0e240c6ce3c9e5fd05defa3fc2b5bde5b21a9d6":
        raise ValueError("wrong saved comparison revision")
    output = ROOT / f"ep16-results-{uuid.uuid4().hex[:10]}"
    log = output.with_suffix(".log")
    command = [
        sys.executable, str(run_suite.BENCHMARK),
        "--binary", str(ROOT / "build/src/moonep/combine_ht/tilexr_combine_ht_test"),
        "--hostfile", str(ROOT / "ep16.hostfile"),
        "--comm-id", f"{run_suite.RANK0}:{bootstrap_port()}", "--domain", "0",
        "--git-revision", REVISION, "--routes", str(ROOT / "routes.u8"),
        "--cann-version", previous["cann_version"], "--driver-version", previous["driver_version"],
        "--cycles-per-us", str(previous["cycles_per_us"]), "--output", str(output),
        "--warmup", str(previous["warmup"]), "--rounds", str(previous["rounds"]), "--timeout", "720",
        "--mpirun", str(ROOT / "hydra_launch.py"), "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof",
    ]
    with log.open("wb") as stream:
        verify = subprocess.run([sys.executable, str(ROOT / "hydra_launch.py"), "--verify"],
                                stdout=stream, stderr=subprocess.STDOUT, timeout=75)
        if verify.returncode:
            run_suite.failure(output, log, verify.returncode)
            return 1
        init = 'source "$1" && shift && exec "$@"'
        proc = subprocess.run(["bash", "-c", init, "--", run_suite.SET_ENV, *command],
                              stdout=stream, stderr=subprocess.STDOUT)
    if proc.returncode:
        run_suite.failure(output, log, proc.returncode)
        return 1

    current = run_suite.decode(output / "manifest.json")
    keys = ("cases", "shape", "warmup", "rounds", "cann_version", "driver_version",
            "cycles_per_us", "routes_sha256", "custom_order_sha256", "hosts")
    for name in keys:
        if current[name] != previous[name]:
            raise ValueError(f"baseline mismatch in {name}, output={output}")
    comparisons = {}
    legacy = ROOT.parent / "legacy-4d23834-98975183bc/ep16-results-1e92356a40"
    for case in current["cases"]:
        name = case["id"]
        perf = output / name / "performance"
        if run_suite.decode(perf / "meta.json")["clock_align"] is not True:
            raise ValueError(f"clock alignment missing for {name}")
        for rank in range(16):
            rank_meta = run_suite.decode(perf / f"rank-{rank}" / "meta.json")
            original = run_suite.decode(BASELINE / name / "performance" / f"rank-{rank}" / "meta.json") \
                if not (BASELINE / name / "reused_measurement.json").is_file() else None
            if original is None:
                origin = run_suite.decode(BASELINE / name / "reused_measurement.json")["source"]
                original = run_suite.decode(Path(origin) / "performance" / f"rank-{rank}" / "meta.json")
            if rank_meta["device"] != original["device"] or rank_meta["hostname"] != original["hostname"]:
                raise ValueError(f"rank placement mismatch for {name}/{rank}")
        aligned = run_suite.decode(output / name / "summary.json")
        baseline = run_suite.decode(BASELINE / name / "summary.json")
        old = run_suite.decode(legacy / name / "summary.json")
        comparisons[name] = {
            "4d23834_msprof_median_us": old["kernel_us"]["median"],
            "a0e240c_msprof_median_us": baseline["kernel_us"]["median"],
            "24ef327_msprof_median_us": aligned["kernel_us"]["median"],
            "a0e240c_msprof_p95_us": baseline["kernel_us"]["p95"],
            "24ef327_msprof_p95_us": aligned["kernel_us"]["p95"],
        }
    run_suite.REVISION = REVISION
    run_suite.summarize(output)
    print(json.dumps({"comparisons": comparisons, "output": str(output), "revision": REVISION,
                      "route_sha256": current["routes_sha256"],
                      "profiles": current["representative_cases"], "ranks_per_case_round": 16,
                      "clock_align": True, "binary_sha256": current["binary_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
