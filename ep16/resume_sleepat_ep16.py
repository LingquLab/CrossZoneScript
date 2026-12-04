"""Recover only the missing aligned EP16 measurement and collect profiles."""
import json
import shlex
from pathlib import Path

import paramiko

from deploy import run
from launch_legacy import ROUTES_SHA256, remote_argv
from resume_deploy import FIRST, SECOND
from retest_ep16 import BINARY, VERIFY
from sleepat_ep16 import REVISION

ROOT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-24ef327-a8dde2a7c6"
FAILED = "ep16-results-c5aaf5599f"
BINARY_SHA256 = "c1d151d67d045e7f74b6f1888651e10934582174bcec7ed1c98533c8f9e4e4be"
REMOTE = r"""
import csv
import json
from pathlib import Path
import shutil
import sys
import uuid

root = Path(sys.argv[1])
previous = root / sys.argv[2]
revision = sys.argv[3]
routes_sha = sys.argv[4]
binary_sha = sys.argv[5]
prefix = root / "source/tests/moonep_combine_ht/perf_suite/common"
sys.path[:0] = [str(root), str(prefix)]
import cluster_bench
import run_sleepat_bench
import run_suite

manifest = run_suite.decode(previous / "manifest.json")
baseline = run_suite.decode(run_sleepat_bench.BASELINE / "manifest.json")
keys = ("cases", "shape", "warmup", "rounds", "cann_version", "driver_version",
        "cycles_per_us", "routes_sha256", "custom_order_sha256", "hosts")
if any(manifest[key] != baseline[key] for key in keys):
    raise ValueError("saved measurements differ from the baseline setup")
if (manifest["commit"], manifest["routes_sha256"], manifest["binary_sha256"]) != (revision, routes_sha, binary_sha):
    raise ValueError("saved measurements have different provenance")
saved = {case["id"]: case for case in manifest["cases"]
         if (previous / case["id"] / "summary.json").is_file()}
missing = set(case["id"] for case in manifest["cases"]) - saved.keys()
if len(saved) != 5 or missing != {"EP16-chunk4096-reuse"}:
    raise ValueError("saved run does not have exactly one incomplete case")

output = root / f"ep16-recovery-{uuid.uuid4().hex[:10]}"
log = output.with_suffix(".log")
launch = cluster_bench.launch
expected = {(rank, round_id) for rank in range(16) for round_id in range(manifest["rounds"])}

def resume(args, case_dir, case, profile=False):
    name = case["id"]
    if profile or name not in saved:
        return launch(args, case_dir, case, profile)
    if case != saved[name] or args.devices != list(range(8)):
        raise ValueError(f"saved case configuration differs: {name}")
    source = previous / name
    meta = run_suite.decode(source / "performance/meta.json")
    if meta["clock_align"] is not True or meta["devices"] != args.devices:
        raise ValueError(f"saved case lacks the aligned placement: {name}")
    csv_path = source / "raw_rounds.csv"
    with csv_path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    observed = {(int(row["rank"]), int(row["round"])) for row in rows}
    if len(rows) != len(expected) or observed != expected:
        raise ValueError(f"saved measurement is incomplete: {name}")
    shutil.copyfile(csv_path, case_dir / "raw_rounds.csv")
    cluster_bench.write_json(case_dir / "reused_measurement.json", {"source": str(source)})
    return run_suite.decode(source / "summary.json"), manifest["hosts"]

cluster_bench.launch = resume
sys.argv = [
    str(prefix / "cluster_bench.py"), "--output", str(output),
    "--binary", str(root / "build/src/moonep/combine_ht/tilexr_combine_ht_test"),
    "--hostfile", str(root / "ep16.hostfile"),
    "--comm-id", f"{run_suite.RANK0}:{run_sleepat_bench.bootstrap_port()}", "--domain", "0",
    "--git-revision", revision, "--routes", str(root / "routes.u8"),
    "--cann-version", manifest["cann_version"], "--driver-version", manifest["driver_version"],
    "--cycles-per-us", str(manifest["cycles_per_us"]), "--warmup", str(manifest["warmup"]),
    "--rounds", str(manifest["rounds"]), "--timeout", "720",
    "--mpirun", str(root / "hydra_launch.py"), "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof",
]
try:
    with log.open("w") as stream:
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = stream
        try:
            cluster_bench.main("EP16")
        finally:
            sys.stdout, sys.stderr = old_out, old_err
except (SystemExit, ValueError, OSError) as error:
    run_suite.failure(output, log, getattr(error, "code", 1))
    sys.exit(1)

current = run_suite.decode(output / "manifest.json")
if any(current[key] != baseline[key] for key in keys):
    raise ValueError(f"recovery conditions differ from baseline: {output}")
if current["binary_sha256"] != binary_sha or current["commit"] != revision:
    raise ValueError(f"recovery binary identity differs: {output}")
def rank_meta(directory, rank):
    receipt = directory / "reused_measurement.json"
    if receipt.is_file():
        directory = Path(run_suite.decode(receipt)["source"])
    return run_suite.decode(directory / "performance" / f"rank-{rank}" / "meta.json")

legacy = root.parent / "legacy-4d23834-98975183bc/ep16-results-1e92356a40"
comparisons = {}
for case in current["cases"]:
    name = case["id"]
    for rank in range(16):
        aligned_rank = rank_meta(output / name, rank)
        old_rank = rank_meta(run_sleepat_bench.BASELINE / name, rank)
        if (aligned_rank["device"], aligned_rank["hostname"]) != (old_rank["device"], old_rank["hostname"]):
            raise ValueError(f"recovery rank placement differs: {name}/{rank}")
    comparisons[name] = {}
    for label, directory in (("4d23834", legacy), ("a0e240c", run_sleepat_bench.BASELINE),
                             ("24ef327", output)):
        summary = run_suite.decode(directory / name / "summary.json")
        comparisons[name][label] = [round(summary["kernel_us"][key], 3) for key in ("median", "p95")]
    aligned = run_suite.decode(output / name / "summary.json")
    comparisons[name]["aligned_acl_event_us"] = [round(aligned["acl_us"][key], 3) for key in ("median", "p95")]
run_suite.REVISION = revision
run_suite.summarize(output)
print(json.dumps({"comparisons": comparisons, "output": str(output), "revision": revision,
                  "route_sha256": routes_sha, "binary_sha256": binary_sha,
                  "profiles": current["representative_cases"], "reused": sorted(saved),
                  "measured": sorted(missing), "ranks": 16, "rounds": current["rounds"]}))
"""


def main():
    import logging
    import os
    from deploy import connect
    from dpapi import dpapi_transform
    from sleepat_ep16 import report

    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    for entry in (FIRST, SECOND):
        try:
            client = connect(entry, credentials[entry])
            break
        except (OSError, paramiko.SSHException):
            continue
    else:
        return report("connect")

    verify = shlex.join(["bash", "-c", VERIFY, "--", ROOT, REVISION,
                        BINARY_SHA256, BINARY, ROUTES_SHA256, "routes.u8"])
    with client:
        for host in (FIRST, SECOND):
            status, output = run(client, remote_argv(entry, host, verify), 25)
            if status:
                return report("verify_saved_build", {"host": host, "exit": status})
        init = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 && exec "$@"'
        argv = ["bash", "-c", init, "--", "timeout", "-k", "20s", "3300s", "python3", "-c", REMOTE,
                ROOT, FAILED, REVISION, ROUTES_SHA256, BINARY_SHA256]
        status, output = run(client, remote_argv(entry, FIRST, shlex.join(argv)), 3340)
    if status:
        return report("resume_benchmark", {"exit": status, "evidence": output[-2200:]})
    matches = [line for line in output.splitlines() if line.startswith("{")]
    if len(matches) != 2:
        return report("verify_recovery_output")
    print(json.dumps(json.loads(matches[-1])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
