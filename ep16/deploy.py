"""Fetch the pinned revision on the bridge, then upload and build on both servers."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shlex
import sys
import uuid

import paramiko

from dpapi import dpapi_transform
from preflight import HOSTS, PinnedHostKey, ed25519_transport
from source_bundle import prepare

REMOTE_ROOT = "/var/tmp/tilexr-ep16-1fe52041"


def connect(host, credential):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(PinnedHostKey())
    try:
        client.connect(host, username=credential["username"], password=credential["password"],
                       allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10,
                       auth_timeout=10, transport_factory=ed25519_transport)
    except BaseException:
        client.close()
        raise
    return client


def run(client, command, timeout):
    stdin, stdout, stderr = client.exec_command(command + " 2>&1", timeout=timeout)
    stdin.close()
    data = stdout.read(12288).decode("utf-8", errors="replace")
    if len(data) >= 11000:
        stdout.channel.close()
        return 122, "output_limit"
    return stdout.channel.recv_exit_status(), data


def stage_host(host, credential, archive, digest, deployment, *, connection=None):
    report = {"host": host, "path": deployment}
    step = "connect"
    try:
        with (nullcontext(connection) if connection is not None else connect(host, credential)) as client:
            step = "mkdir"
            target = shlex.quote(deployment)
            status, _ = run(client, f"umask 077 && mkdir -p {REMOTE_ROOT} && mkdir {target}", 20)
            if status:
                return {**report, "status": step, "exit": status}
            step = "sftp"
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                with sftp.open(f"{deployment}/source.tar.gz", "wxb") as stream:
                    stream.set_pipelined(True)
                    stream.write(archive)
            step = "checksum_and_extract"
            command = (
                f"cd {target} && "
                f"printf '%s  source.tar.gz\\n' {digest} | sha256sum -c >archive.log && "
                "tar -xzf source.tar.gz >>archive.log 2>&1"
            )
            status, _ = run(client, command, 60)
            if status:
                return {**report, "status": step, "exit": status}
            step = "build"
            status, output = run(client, f"timeout -k 10s 560s bash {target}/build.sh {target}", 590)
        lines = [re.sub(r"[\x00-\x1f\x7f]", " ", line)[:450] for line in output.splitlines()]
        return {**report, "status": "built" if status == 0 and "stage=built" in lines else step,
                "exit": status, "output": lines[:24]}
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        return {**report, "status": step, "error": type(error).__name__}


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    stage = Path.cwd() / f"ep16-deploy-{uuid.uuid4().hex[:10]}"
    stage.mkdir()
    try:
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
        entry = Path(__file__).with_name("build.sh")
        archive, status = prepare(entry, stage, support=(entry.with_name("prepare_rootinfo.py"),))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(json.dumps({"stage": "source_or_credentials", "error": type(error).__name__}), file=sys.stderr)
        return 1
    if archive is None:
        print(json.dumps(status), file=sys.stderr)
        return 1
    digest = hashlib.sha256(archive).hexdigest()
    deployment = f"{REMOTE_ROOT}/{stage.name}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(stage_host, host, credentials[host], archive, digest, deployment) for host in HOSTS]
        reports = [job.result() for job in jobs]
    failed = any(row["status"] != "built" for row in reports)
    print(json.dumps({**status, "archive_sha256": digest, "servers": reports}),
          file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
