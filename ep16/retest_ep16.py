"""Rerun the two verified EP16 builds serially on the original 16 devices."""

import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT
from launch_legacy import EP16, ROUTES_SHA256, remote_argv
from resume_deploy import FIRST, SECOND

BUILDS = (
    ("4d238343dac89f139b5f3ba709f08fe300085394",
     "/var/tmp/tilexr-ep16-1fe52041/legacy-4d23834-98975183bc",
     "29cc267cf3f6aa0229c489e24a0e5b1b2fde4a67a2ea2b2ef94910917173db87",
     "routes.u8", ("legacy_ep16.py", "--suite")),
    ("a0e240c6ce3c9e5fd05defa3fc2b5bde5b21a9d6",
     DEPLOYMENT, "f8fd10cc57f78272b675227f3f84df34bdc3a908dea274edd69c63810831aa02",
     f"{EP16}/routes.u8", ("run_suite.py",)),
)
BINARY = "build/src/moonep/combine_ht/tilexr_combine_ht_test"
VERIFY = r"""
set -eo pipefail
cd "$1"
test "$(cat revision.txt)" = "$2"
test -r udma-rootinfo-clos.json
printf '%s  %s\n' "$3" "$4" "$5" "$6" | sha256sum -c
"""
MANIFEST = r"""
import json
from pathlib import Path
import sys
manifest = json.loads(Path(sys.argv[1], "manifest.json").read_text())
print(json.dumps({name: manifest[name] for name in ("commit", "binary_sha256", "routes_sha256")}))
"""


def parse(output):
    matches = [line for line in output.splitlines() if line.startswith("{")]
    return json.loads(matches[-1]) if matches else {"error": output[-950:].strip()}


def retest(client, entry, build):
    revision, deployment, binary_sha, routes, launcher = build
    verify = shlex.join(["bash", "-c", VERIFY, "--", deployment, revision,
                        binary_sha, BINARY, ROUTES_SHA256, routes])
    for host in (FIRST, SECOND):
        status, output = run(client, remote_argv(entry, host, verify), 25)
        if status:
            return status, {"stage": "verify_inputs", "host": host, "evidence": output.splitlines()[-5:]}
    argv = ["timeout", "-k", "20s", "7140s", "python3", f"{deployment}/{launcher[0]}", *launcher[1:]]
    status, output = run(client, remote_argv(entry, FIRST, shlex.join(argv)), 7170)
    record = parse(output)
    if status:
        return status, record
    read_manifest = shlex.join(["python3", "-c", MANIFEST, record["output"]])
    status, output = run(client, remote_argv(entry, FIRST, read_manifest), 20)
    expected = {"commit": revision, "binary_sha256": binary_sha, "routes_sha256": ROUTES_SHA256}
    if status or parse(output) != expected or record["revision"] != revision:
        return 1, {"stage": "verify_result_manifest", "output": record["output"]}
    for case in record["summary"].values():
        values = case["msprof_slowest_rank_us_by_round"]
        case["msprof_p95_us"] = sorted(values)[18]
        case["msprof_min_us"] = min(values)
        case["msprof_max_us"] = max(values)
    return 0, record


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
        print(json.dumps({"stage": "connect", "attempts": errors}), file=sys.stderr)
        return 1

    results = {}
    with client:
        for build in BUILDS:
            status, result = retest(client, entry, build)
            key = build[0][:7]
            if status:
                completed = {name: value["output"] for name, value in results.items()}
                print(json.dumps({"revision": key, "exit": status, "completed": completed, "failure": result}),
                      file=sys.stderr)
                return 1
            results[key] = result
    print(json.dumps({"routes_sha256": ROUTES_SHA256, "results": results}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
