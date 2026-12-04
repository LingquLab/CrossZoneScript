"""Verify the CQ polling fix on the documented ordinary FullMesh and CLOS matrices."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import re
import sys

import paramiko

from deploy import LOCAL, REMOTE, REVISION, connect, password, remote_run
from diagnose import PREP, get_source
from validate import run

BUILD = PREP.split("\nstage=probe\n", 1)[0] + "\nprintf 'stage=built\\n'\n"


def build(host, secret, workspace, archive, digest):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, _, _ = remote_run(client, ["mkdir", "-m", "700", "--", workspace], 12)
            if rc:
                return {"host": host, "stage": "workspace", "exit": rc}
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                with sftp.open(workspace + "/diagnostic-source.tar", "wb") as target:
                    target.write(archive)
            rc, output, errors = remote_run(
                client, ["timeout", "--kill-after=10", "250", "bash", "-c", BUILD, "build",
                         REMOTE, workspace, digest, "0"], 265,
            )
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "stage": "ssh_or_transfer", "error": type(exc).__name__}
    (LOCAL / f"cq-fix-build-{host}.log").write_bytes(output + b"\n" + errors)
    lines = output.decode(errors="replace").splitlines()
    return {"host": host, "exit": rc, "built": "stage=built" in lines,
            "stages": [line for line in lines if re.fullmatch(r"stage=[a-z_]+ exit=\d+", line)]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    revision = args["revision"]
    if len(hosts) != 2 or len(set(hosts)) != 2 or not re.fullmatch(r"[a-f0-9]{40}", revision):
        parser.error("specify two distinct hosts and the exact fix revision")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    archive = get_source(args["branch"], revision, LOCAL / f"tilexr-{revision[:8]}")
    digest = sha256(archive).hexdigest()
    workspace = REMOTE + "-fixed-" + revision[:8]
    secret = password()
    with ThreadPoolExecutor(max_workers=2) as pool:
        build_jobs = [pool.submit(build, host, secret, workspace, archive, digest) for host in hosts]
        builds = [job.result() for job in build_jobs]
        available = [row["host"] for row in builds if row.get("exit") == 0 and row.get("built")]
        mesh_jobs = [pool.submit(run, host, secret, "fullmesh", "cqfix", "127.0.0.1", 0, 30100, workspace)
                     for host in available]
        mesh = [job.result() for job in mesh_jobs]
        clos = []
        if len(available) == 2:
            clos_jobs = [pool.submit(run, host, secret, "clos", "cqfix", hosts[0], index, 30200, workspace)
                         for index, host in enumerate(hosts)]
            clos = [job.result() for job in clos_jobs]
    report = {"revision": revision, "baseline": REVISION, "workspace": workspace,
              "builds": builds, "fullmesh": mesh, "clos": clos}
    passed = len(mesh) == len(clos) == 2 and all(row.get("remote_exit") == 0 for row in mesh + clos)
    print(json.dumps(report, separators=(",", ":")), file=sys.stdout if passed else sys.stderr)
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
