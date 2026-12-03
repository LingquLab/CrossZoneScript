"""Stage the session launch scripts and execute the full EP16 matrix."""

from concurrent.futures import ThreadPoolExecutor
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
HOST_NAMES = ("B01-CPU1", "B01-CPU2")
SOURCE = Path(__file__).resolve().parent


def install(host, credentials):
    try:
        with connect(host, credentials[host]) as client, client.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            for name in ("hydra_launch.py", "run_suite.py", "prepare_rootinfo.py"):
                path = f"{DEPLOYMENT}/{name}"
                staging = path + ".staged"
                with sftp.open(staging, "wb") as stream:
                    stream.write((SOURCE / name).read_bytes())
                sftp.chmod(staging, 0o700)
                sftp.posix_rename(staging, path)
            with sftp.open(f"{DEPLOYMENT}/hostnames.json", "wb") as stream:
                stream.write(json.dumps(HOST_NAMES).encode("ascii"))
            with sftp.open(f"{DEPLOYMENT}/ep16.hostfile", "wb") as stream:
                stream.write(f"{FIRST} slots=8\n{SECOND} slots=8\n".encode("ascii"))
            command = f"cd {shlex.quote(DEPLOYMENT)} && python3 prepare_rootinfo.py"
            status, evidence = run(client, command, 20)
        return {"host": host, "status": "ready" if not status else "rootinfo",
                "rootinfo": evidence.splitlines()[:4]}
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        return {"host": host, "status": type(error).__name__}


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    step = "credentials"
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
        step = "stage_launch"
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(install, host, credentials) for host in (FIRST, SECOND)]
            stages = [job.result() for job in jobs]
        if any(stage["status"] != "ready" for stage in stages):
            print(json.dumps(stages), file=sys.stderr)
            return 1
        step = "run_suite"
        with connect(FIRST, credentials[FIRST]) as client:
            command = shlex.join(["timeout", "-k", "20s", "7140s", "python3", f"{DEPLOYMENT}/run_suite.py"])
            status, output = run(client, command, 7170)
        print(output.strip(), file=sys.stderr if status else sys.stdout)
        return int(bool(status))
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        print(json.dumps({"stage": step, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
