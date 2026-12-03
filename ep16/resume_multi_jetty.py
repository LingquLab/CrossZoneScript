"""Stage the built MoonEP kernel next to the EP loader and resume the b57d03e run."""

import json
import logging
import os
from pathlib import Path
import re
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_legacy import remote_argv
from resume_deploy import FIRST, SECOND

DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/legacy-b57d03e-b4f1244180"
STAGE = r"""
set -eo pipefail
cd "$1"
test "$(cat revision.txt)" = b57d03e611322216e00ea5513c068b89bf159f1c
printf '%s  %s\n' d36e7285f8ea3a088150585cbb162705c98fb8d866c84306251b92b05401c2de \
    build/src/moonep/combine_ht/tilexr_combine_ht_test | sha256sum -c >&2
name=tilexr_moonep_combine_ht_kernel.o
source="build/src/moonep/combine_ht/tilexr/kernels/$name"
test -s "$source"
target="build/src/ep/combine_ht/tilexr/kernels/$name"
mkdir -p "$(dirname "$target")"
if [[ ! -e "$target" ]]; then
    cp -- "$source" "$target"
fi
cmp -s -- "$source" "$target"
sha256sum "$target" | cut -d' ' -f1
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
        print(json.dumps({"stage": "connect", "attempts": errors}), file=sys.stderr)
        return 1
    hashes = {}
    with client:
        command = shlex.join(["bash", "-c", STAGE, "--", DEPLOYMENT])
        for host in (FIRST, SECOND):
            status, output = run(client, remote_argv(entry, host, command), 25)
            found = re.findall(r"^[a-f0-9]{64}$", output, flags=re.MULTILINE)
            if status or len(found) != 1:
                print(json.dumps({"stage": "stage_kernel", "host": host, "exit": status,
                                  "evidence": output.splitlines()[-6:]}), file=sys.stderr)
                return 1
            hashes[host] = found[0]
        if len(set(hashes.values())) != 1:
            print(json.dumps({"stage": "stage_kernel", "hashes": hashes}), file=sys.stderr)
            return 1
        launch = shlex.join(["timeout", "-k", "20s", "7140s", "python3",
                             f"{DEPLOYMENT}/legacy_ep16.py", "--suite"])
        status, output = run(client, remote_argv(entry, FIRST, launch), 7170)
    matches = [line for line in output.splitlines() if line.startswith("{")]
    evidence = json.loads(matches[-1]) if matches else {"error": output[-1500:]}
    print(json.dumps({"kernel_sha256": hashes[FIRST], "benchmark": evidence}),
          file=sys.stderr if status else sys.stdout)
    return int(bool(status))


if __name__ == "__main__":
    sys.exit(main())
