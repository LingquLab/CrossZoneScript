"""Stage the session launch scripts and execute the full EP16 matrix."""

import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from resume_deploy import FIRST, SECOND

DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/ep16-deploy-c2f5bbe4e6"
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=6"]
SOURCE = Path(__file__).resolve().parent
TOPOLOGY_DIRS = {FIRST: "topology-probe.J5kAuonX", SECOND: "topology-probe.as5NPjB2"}


def install(client, host, peer):
    files = {
        name: (SOURCE / name).read_bytes()
        for name in ("hydra_launch.py", "run_suite.py", "prepare_rootinfo.py")
    }
    files["hostnames.json"] = json.dumps(["B01-CPU1", "B01-CPU2"]).encode("ascii")
    files["ep16.hostfile"] = f"{FIRST} slots=8\n{SECOND} slots=8\n".encode("ascii")
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(30)
        for name, data in files.items():
            target = f"{DEPLOYMENT}/{name}"
            staging = target + ".staged"
            with sftp.open(staging, "wb") as stream:
                stream.write(data)
            sftp.chmod(staging, 0o700)
            sftp.posix_rename(staging, target)
    copy = ["scp", "-p", "-q", *SSH_OPTIONS, *files, f"{peer}:{DEPLOYMENT}/"]
    def prepare(target):
        source = f"{TOPOLOGY_DIRS[target]}/generated-rootinfo.json"
        return f"cd {shlex.quote(DEPLOYMENT)} && python3 prepare_rootinfo.py {shlex.quote(source)}"

    prepare_peer = shlex.join(["ssh", *SSH_OPTIONS, peer, prepare(peer)])
    return run(client, f"cd {shlex.quote(DEPLOYMENT)} && {shlex.join(copy)} && ({prepare(host)}) && {prepare_peer}", 90)


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    step = "credentials"
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
        step = "connect"
        failures = []
        for host, peer in ((FIRST, SECOND), (SECOND, FIRST)):
            try:
                client = connect(host, credentials[host])
                break
            except (OSError, paramiko.SSHException) as error:
                failures.append({"host": host, "error": type(error).__name__})
        else:
            print(json.dumps({"stage": step, "attempts": failures}), file=sys.stderr)
            return 1
        with client:
            step = "stage_launch"
            status, output = install(client, host, peer)
            if status:
                print(json.dumps({"stage": step, "host": host, "peer": peer, "exit": status,
                                  "evidence": output.splitlines()[-6:]}), file=sys.stderr)
                return 1
            step = "run_suite"
            command = shlex.join(["timeout", "-k", "20s", "7140s", "python3", f"{DEPLOYMENT}/run_suite.py"])
            if host != FIRST:
                command = shlex.join(["ssh", *SSH_OPTIONS, FIRST, command])
            status, output = run(client, command, 7170)
        print(output.strip(), file=sys.stderr if status else sys.stdout)
        return int(bool(status))
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        print(json.dumps({"stage": step, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
