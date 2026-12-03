"""Resume the missing upload using the archive already verified by the first server."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run, stage_host
from dpapi import dpapi_transform

FIRST, SECOND = "141.62.19.18", "141.62.19.63"
DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/ep16-deploy-1120a4d7b4"
ARCHIVE_SHA256 = "26f606a07831fab85e98ea0d583a315f00f83cbef9a3cdf9684f91eff8f4b5b0"

ENV_PROBE = r"""
printf 'arch=%s\n' "$(uname -m)"
printf 'hostname=%s\n' "$(hostname)"
printf 'disk_free_kib=%s\n' "$(df -Pk "$1" | awk 'NR==2{print $4}')"
printf 'ipv4=%s\n' "$(ip -o -4 addr show scope global | awk '{print $4}' | paste -sd,)"
for tool in ompi_info mpirun.openmpi sshfs mount.nfs; do
    printf '%s=%s\n' "$tool" "$(command -v "$tool" || true)"
done
printf 'peer_ssh_exit='
timeout 7 ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=5 "$2" true >/dev/null 2>&1
printf '%s\n' "$?"
driver=/usr/local/Ascend/driver/version.info
if [[ -r "$driver" ]]; then grep -E '^[Vv]ersion=[[:alnum:].+_-]+$' "$driver" | head -n1; fi
"""


def environment(host, peer, credential):
    try:
        with connect(host, credential) as client:
            argv = ["timeout", "20", "bash", "-c", ENV_PROBE, "--", DEPLOYMENT, peer]
            status, output = run(client, shlex.join(argv), 25)
        return {"host": host, "exit": status, "details": output.splitlines()[:12]}
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        return {"host": host, "error": type(error).__name__}


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    step = "credentials"
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
        step = "read_first_archive"
        with connect(FIRST, credentials[FIRST]) as client, client.open_sftp() as sftp:
            sftp.get_channel().settimeout(45)
            remote_archive = f"{DEPLOYMENT}/source.tar.gz"
            if sftp.stat(remote_archive).st_size > 120 * 1024 * 1024:
                raise ValueError("archive exceeds the transfer budget")
            with io.BytesIO() as stream:
                sftp.getfo(remote_archive, stream, max_concurrent_prefetch_requests=32)
                archive = stream.getvalue()
        step = "verify_archive"
        if hashlib.sha256(archive).hexdigest() != ARCHIVE_SHA256:
            print(json.dumps({"stage": step, "status": "checksum_failed"}), file=sys.stderr)
            return 1
        step = "resume_build"
        second = stage_host(SECOND, credentials[SECOND], archive, ARCHIVE_SHA256, DEPLOYMENT)
        if second["status"] != "built":
            print(json.dumps(second), file=sys.stderr)
            return 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(environment, host, peer, credentials[host])
                       for host, peer in ((FIRST, SECOND), (SECOND, FIRST))]
            evidence = [future.result() for future in futures]
        print(json.dumps({"resumed": second, "environment": evidence}))
        return 0
    except (OSError, ValueError, KeyError, paramiko.SSHException) as error:
        print(json.dumps({"stage": step, "error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
