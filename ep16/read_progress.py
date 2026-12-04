"""Read status from the current EP16 benchmark's saved output on rank zero."""

import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS
from resume_deploy import FIRST, SECOND

PROBE = r"""
from pathlib import Path
import json
import sys

root = Path(sys.argv[1])
logs = sorted(root.glob("ep16-results-*.log"), key=lambda path: path.stat().st_mtime)
if not logs:
    print(json.dumps({"output": None}))
    sys.exit()
log = logs[-1]
output = log.with_suffix("")
cases = {}
for case in sorted(output.glob("EP16-*")):
    performance = case / "performance"
    profile = case / "profile_typical"
    cases[case.name] = {
        "performance_summary": (case / "summary.json").is_file(),
        "rank_results": len(list(performance.glob("rank-*"))),
        "rank0_captures": len(list((performance / "rank-0").glob("*.records"))),
        "profile_summary": (profile / "phase_metrics.json").is_file(),
    }
with log.open("rb") as stream:
    stream.seek(max(0, log.stat().st_size - 6000))
    tail = stream.read().decode(errors="replace").splitlines()[-6:]
print(json.dumps({"output": str(output), "cases": cases, "tail": [line[:260] for line in tail]}))
"""


def main(timeout=12):
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    command = shlex.join(["timeout", str(timeout), "python3", "-c", PROBE, DEPLOYMENT])
    errors = []
    for host in (FIRST, SECOND):
        try:
            with connect(host, credentials[host]) as client:
                remote = command if host == FIRST else shlex.join(["ssh", *SSH_OPTIONS, FIRST, command])
                exit_code, output = run(client, remote, timeout + 13)
            print(output.strip(), file=sys.stderr if exit_code else sys.stdout)
            return int(bool(exit_code))
        except (OSError, paramiko.SSHException) as error:
            errors.append({"host": host, "error": type(error).__name__})
    print(json.dumps(errors), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
