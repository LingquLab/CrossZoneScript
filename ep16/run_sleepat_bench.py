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
BASELINE_REVISION = "a0e240c6ce3c9e5fd05defa3fc2b5bde5b21a9d6"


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


def main(revision=REVISION, baseline=BASELINE, baseline_revision=BASELINE_REVISION, mode="benchmark"):
    if mode not in ("benchmark", "one-round"):
        raise ValueError("unsupported EP16 run mode")
    if (ROOT / "revision.txt").read_text().strip() != revision:
        raise ValueError("wrong EP16 source revision")
    baseline = Path(baseline)
    previous = run_suite.decode(baseline / "manifest.json")
    if previous["commit"] != baseline_revision:
        raise ValueError("wrong saved comparison revision")
    output = ROOT / f"ep16-results-{uuid.uuid4().hex[:10]}"
    log = output.with_suffix(".log")
    command = [
        sys.executable, str(run_suite.BENCHMARK),
        "--binary", str(ROOT / "build/src/moonep/combine_ht/tilexr_combine_ht_test"),
        "--hostfile", str(ROOT / "ep16.hostfile"),
        "--comm-id", f"{run_suite.RANK0}:{bootstrap_port()}", "--domain", "0",
        "--git-revision", revision, "--routes", str(ROOT / "routes.u8"),
        "--cann-version", previous["cann_version"], "--driver-version", previous["driver_version"],
        "--cycles-per-us", str(previous["cycles_per_us"]), "--output", str(output),
        "--mpirun", str(ROOT / "hydra_launch.py"),
    ]
    if mode == "one-round":
        command += ["--case", "EP16-chunk512-pipeline", "--warmup", "0", "--rounds", "1", "--timeout", "180"]
    else:
        command += ["--warmup", str(previous["warmup"]), "--rounds", str(previous["rounds"]), "--timeout", "720",
                    "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof"]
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
    if mode == "one-round":
        print(json.dumps({"output": str(output), "revision": current["commit"],
                          "route_sha256": current["routes_sha256"], "binary_sha256": current["binary_sha256"],
                          "result": "one-round correctness checks passed"}))
        return 0
    keys = ("cases", "shape", "warmup", "rounds", "cann_version", "driver_version",
            "cycles_per_us", "routes_sha256", "custom_order_sha256", "hosts")
    for name in keys:
        if current[name] != previous[name]:
            raise ValueError(f"baseline mismatch in {name}, output={output}")
    comparisons = {}
    for case in current["cases"]:
        name = case["id"]
        perf = output / name / "performance"
        run = run_suite.decode(perf / "meta.json")
        if run["clock_align"] is not True:
            raise ValueError(f"clock alignment missing for {name}")
        previous_case = baseline / name
        receipt = previous_case / "reused_measurement.json"
        previous_capture = Path(run_suite.decode(receipt)["source"]) if receipt.is_file() else previous_case
        for rank in range(16):
            rank_meta = run_suite.decode(perf / f"rank-{rank}" / "meta.json")
            original = run_suite.decode(previous_capture / "performance" / f"rank-{rank}" / "meta.json")
            if rank_meta["device"] != original["device"] or rank_meta["hostname"] != original["hostname"]:
                raise ValueError(f"rank placement mismatch for {name}/{rank}")
        aligned = run_suite.decode(output / name / "summary.json")
        control = run_suite.decode(previous_case / "summary.json")
        comparisons[name] = {}
        for label, data in ((baseline_revision[:7], control), (revision[:7], aligned)):
            comparisons[name][label] = {
                metric: [round(data[metric][key], 3) for key in ("median", "p95")]
                for metric in ("kernel_us", "operator_us", "acl_us")
            }
    run_suite.REVISION = revision
    run_suite.summarize(output)
    print(json.dumps({"comparisons": comparisons, "output": str(output), "revision": revision,
                      "baseline_revision": baseline_revision,
                      "route_sha256": current["routes_sha256"],
                      "profiles": current["representative_cases"], "ranks_per_case_round": 16,
                      "clock_align": True, "binary_sha256": current["binary_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
