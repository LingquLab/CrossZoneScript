"""Build and measure a pinned server-dedup revision on the same EP16 pair."""

import hashlib
import json
import logging
import os
from pathlib import Path
import shlex
import sys
import uuid

import paramiko

from deploy import REMOTE_ROOT, connect, run, stage_host
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS
from resume_deploy import FIRST, SECOND
from source_bundle import BRANCH, prepare

REVISION = "4d238343dac89f139b5f3ba709f08fe300085394"
ROUTES_SHA256 = "414eba4db851719014a240a79c14764f533173ee1de3e2090c27e5f71e529ee0"
EP16 = "ep16-results-78d93d6cde"
ROOT = Path(__file__).resolve().parent
BUILD = r"""
set -eo pipefail
cd "$1"
printf '%s  source.tar.gz\n' "$2" | sha256sum -c >archive.log
tar -xzf source.tar.gz >>archive.log 2>&1
timeout -k 10s 560s bash build.sh "$1"
"""
INPUTS = r"""
set -eo pipefail
cd "$1"
cp -- "$2/udma-rootinfo-clos.json" .
cp -- "$2/ep16.hostfile" "$2/hostnames.json" .
cp -- "$2/$3/routes.u8" .
printf '%s  routes.u8\n' "$4" | sha256sum -c
chmod 700 hydra_launch.py
"""


def remote_argv(entry, target, command):
    if target != entry:
        return shlex.join(["ssh", *SSH_OPTIONS, target, command])
    return command


def setup_peer(client, entry, peer, deployment, digest):
    target = shlex.quote(deployment)
    create = remote_argv(entry, peer, f"umask 077 && mkdir {target}")
    copy = shlex.join(["scp", "-q", *SSH_OPTIONS, f"{deployment}/source.tar.gz", f"{peer}:{deployment}/"])
    build = remote_argv(entry, peer, shlex.join(["bash", "-c", BUILD, "--", deployment, digest]))
    return run(client, f"({create}) && {copy} && {build}", 850)


def perform(client, entry, peer, stage, archive, digest):
    deployment = f"{REMOTE_ROOT}/{stage.name}"
    local = stage_host(entry, None, archive, digest, deployment, connection=client)
    if local["status"] != "built":
        return 1, local
    status, output = setup_peer(client, entry, peer, deployment, digest)
    peer_hash = next((line for line in output.splitlines() if line.startswith("binary_sha256=")), None)
    if status or not peer_hash or peer_hash not in local["output"]:
        return 1, {"stage": "peer_build", "path": deployment, "exit": status, "local": local["output"],
                   "peer": output.splitlines()[-12:]}
    prepare_inputs = shlex.join(["bash", "-c", INPUTS, "--", deployment, DEPLOYMENT, EP16, ROUTES_SHA256])
    for host in (FIRST, SECOND):
        status, output = run(client, remote_argv(entry, host, prepare_inputs), 25)
        if status:
            return 1, {"stage": "inputs", "host": host, "path": deployment, "evidence": output.splitlines()[-5:]}
    launch = shlex.join(["timeout", "-k", "20s", "7140s", "python3", f"{deployment}/legacy_ep16.py", "--suite"])
    status, output = run(client, remote_argv(entry, FIRST, launch), 7170)
    json_lines = [line for line in output.splitlines() if line.startswith("{")]
    outcome = json.loads(json_lines[-1]) if json_lines else {"error": output[-1500:]}
    return int(bool(status)), {"path": deployment, "binary_sha256": peer_hash.partition("=")[2],
                               "routes_sha256": ROUTES_SHA256, "benchmark": outcome}


def main(revision=REVISION, branch=BRANCH):
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    step = "credentials"
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
        step = "source"
        stage = Path.cwd() / f"legacy-{revision[:7]}-{uuid.uuid4().hex[:10]}"
        stage.mkdir()
        helpers = tuple(ROOT / name for name in ("legacy_ep16.py", "run_suite.py", "hydra_launch.py"))
        archive, status = prepare(ROOT / "build.sh", stage, revision=revision, branch=branch, support=helpers)
        if archive is None:
            print(json.dumps(status), file=sys.stderr)
            return 1
        step = "connect"
        errors = []
        for entry, peer in ((FIRST, SECOND), (SECOND, FIRST)):
            try:
                client = connect(entry, credentials[entry])
                break
            except (OSError, paramiko.SSHException) as error:
                errors.append({"host": entry, "error": type(error).__name__})
        else:
            print(json.dumps(errors), file=sys.stderr)
            return 1
        step = "deploy_and_launch"
        with client:
            result, evidence = perform(client, entry, peer, stage, archive, hashlib.sha256(archive).hexdigest())
        if not result and evidence["benchmark"].get("revision") != revision:
            result = 1
            evidence["error"] = "benchmark revision did not match the pinned revision"
        print(json.dumps(evidence), file=sys.stderr if result else sys.stdout)
        return result
    except (OSError, ValueError, KeyError, RuntimeError, paramiko.SSHException) as error:
        print(json.dumps({"stage": step, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
