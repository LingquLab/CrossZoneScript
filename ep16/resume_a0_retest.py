"""Recover the missing a0e240c measurement while retaining five verified cases."""

import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_legacy import remote_argv
from resume_deploy import FIRST, SECOND
from retest_ep16 import BINARY, BUILDS, ROUTES_SHA256, VERIFY, parse

FAILED_RUN = "ep16-results-ed3c349aae"
RECOVERY = r"""
import csv
import json
from pathlib import Path
import shutil
import socket
import sys
import uuid

root = Path(sys.argv[1])
previous = root / sys.argv[2]
revision = sys.argv[3]
route_sha = sys.argv[4]
prefix = root / "source/tests/moonep_combine_ht/perf_suite/common"
sys.path[:0] = [str(root), str(prefix)]
import cluster_bench
import run_suite

manifest = json.loads((previous / "manifest.json").read_text())
if manifest["commit"] != revision or manifest["routes_sha256"] != route_sha:
    raise ValueError("saved measurements have different inputs")
saved = {case["id"]: case for case in manifest["cases"]
         if (previous / case["id"] / "summary.json").is_file()}
if len(saved) != 5 or "EP16-chunk4096-reuse" in saved:
    raise ValueError("saved case set differs from the known incomplete run")

with socket.socket() as listener:
    listener.bind(("141.62.19.18", 0))
    port = listener.getsockname()[1]
output = root / f"ep16-recovery-{uuid.uuid4().hex[:10]}"
launch = cluster_bench.launch
expected = {(rank, round_id) for rank in range(16) for round_id in range(20)}


def resume(args, case_dir, case, profile=False):
    name = case["id"]
    if profile or name not in saved:
        return launch(args, case_dir, case, profile)
    if case != saved[name]:
        raise ValueError(f"saved case configuration differs: {name}")
    source = previous / name
    csv_path = source / "raw_rounds.csv"
    with csv_path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    observed = {(int(row["rank"]), int(row["round"])) for row in rows}
    if len(rows) != len(expected) or observed != expected:
        raise ValueError(f"saved measurement is incomplete: {name}")
    shutil.copyfile(csv_path, case_dir / "raw_rounds.csv")
    cluster_bench.write_json(case_dir / "reused_measurement.json", {"source": str(source)})
    return json.loads((source / "summary.json").read_text()), manifest["hosts"]


cluster_bench.launch = resume
sys.argv = [
    str(prefix / "cluster_bench.py"), "--output", str(output),
    "--binary", str(root / "build/src/moonep/combine_ht/tilexr_combine_ht_test"),
    "--hostfile", str(root / "ep16.hostfile"), "--comm-id", f"141.62.19.18:{port}", "--domain", "0",
    "--git-revision", revision, "--routes", str(previous / "routes.u8"),
    "--cann-version", "9.2.0", "--driver-version", "26.2.0.b021", "--cycles-per-us", "1000",
    "--warmup", "5", "--rounds", "20", "--timeout", "720",
    "--mpirun", str(root / "hydra_launch.py"), "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof",
]
log = output.with_suffix(".log")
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
run_suite.summarize(output)
"""


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    errors = []
    for entry in (FIRST, SECOND):
        try:
            client = connect(entry, credentials[entry])
            break
        except (OSError, paramiko.SSHException) as error:
            errors.append({"host": entry, "error": type(error).__name__})
    else:
        print(json.dumps(errors), file=sys.stderr)
        return 1
    revision, root, binary_sha, _, _ = BUILDS[1]
    verify = shlex.join(["bash", "-c", VERIFY, "--", root, revision,
                        binary_sha, BINARY, ROUTES_SHA256, f"{FAILED_RUN}/routes.u8"])
    with client:
        for host in (FIRST, SECOND):
            status, output = run(client, remote_argv(entry, host, verify), 25)
            if status:
                print(json.dumps({"stage": "verify_inputs", "host": host, "exit": status,
                                  "output": output.splitlines()[-4:]}), file=sys.stderr)
                return 1
        init = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 && exec "$@"'
        argv = ["bash", "-c", init, "--", "timeout", "-k", "20s", "3620s", "python3", "-c", RECOVERY,
                root, FAILED_RUN, revision, ROUTES_SHA256]
        status, output = run(client, remote_argv(entry, FIRST, shlex.join(argv)), 3650)
    result = parse(output)
    print(json.dumps(result), file=sys.stderr if status else sys.stdout)
    return int(bool(status))


if __name__ == "__main__":
    sys.exit(main())
