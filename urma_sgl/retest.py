"""Verify the CQ polling fix on the documented ordinary FullMesh and CLOS matrices."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import re
import sys

import paramiko

from deploy import LOCAL, REMOTE, REVISION, connect, deploy, password, remote_run
from diagnose import PREP, get_source
from validate import run, run_connected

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


OCCUPANCY = r"""
export LC_ALL=C
idle=0
for dev in 0 1 2 3 4 5 6 7; do
    if usage=$(timeout 5 npu-smi info -t proc-mem -i "$dev" 2>/dev/null) &&
        ! grep -Eq 'Process [Ii][Dd][[:space:]]*:' <<< "$usage" &&
        grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$dev([[:space:]]|$)|No running processes found" <<< "$usage"; then
        idle=$((idle + 1))
        if [ "$idle" -eq 2 ]; then break; fi
    fi
done
printf '%s\n' "$idle"
"""


def check_idle(host, secret):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, stdout, _ = remote_run(client, ["timeout", "47", "bash", "-c", OCCUPANCY], 52)
            values = re.findall(rb"(?m)^[012]\r?$", stdout)
            return {"host": host, "idle": int(values[-1])} if rc == 0 and values else {"host": host, "stage": "occupancy"}
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "error": type(exc).__name__}


def deploy_fresh(host, secret, archive, digest, baseline, baseline_digest, workspace):
    original = deploy(host, secret, baseline, baseline_digest)
    if original.get("stage") != "built" or original.get("exit") != 0:
        return {"host": host, "baseline_build": original}
    return build(host, secret, workspace, archive, digest)


def existing_pair(hosts, secret, workspace):
    with ExitStack() as stack:
        clients = []
        for host in hosts:
            try:
                client = stack.enter_context(paramiko.SSHClient())
                connect(client, host, secret)
                for artifact in ("urma_probe", "urma_coalesce_kernel.o"):
                    path = f"{workspace}/build/urma_sgl/{artifact}"
                    rc, _, _ = remote_run(client, ["test", "-s", path], 10)
                    if rc:
                        return [{"host": host, "stage": "fixed_build_artifact", "exit": rc}]
                clients.append(client)
            except (OSError, paramiko.SSHException) as exc:
                return [{"host": host, "stage": "ssh", "error": type(exc).__name__}]
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(run_connected, client, host, "clos", "cqfixother",
                                hosts[0], index, 30500, workspace)
                    for index, (host, client) in enumerate(zip(hosts, clients))]
            return [job.result() for job in jobs]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    revision = args["revision"]
    fresh = args.get("fresh_hosts", False)
    if (not 2 <= len(hosts) <= (6 if fresh else 2) or len(set(hosts)) != len(hosts)
            or not re.fullmatch(r"[a-f0-9]{40}", revision)):
        parser.error("specify distinct hosts and the exact fix revision")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    workspace = REMOTE + "-fixed-" + revision[:8]
    secret = password()
    if args.get("reuse_existing_for_clos"):
        rows = existing_pair(hosts, secret, workspace)
        passed = len(rows) == 2 and all(row.get("remote_exit") == 0 for row in rows)
        print(json.dumps({"revision": revision, "clos": rows}, separators=(",", ":")),
              file=sys.stdout if passed else sys.stderr)
        return int(not passed)
    archive = get_source(args["branch"], revision, LOCAL / f"tilexr-{revision[:8]}")
    digest = sha256(archive).hexdigest()
    preflight = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        if fresh:
            with ThreadPoolExecutor(max_workers=len(hosts)) as checks:
                preflight = list(checks.map(lambda host: check_idle(host, secret), hosts))
            eligible = [row["host"] for row in preflight if row.get("idle") == 2]
            baseline = LOCAL / "source.tar.gz"
            baseline_digest = sha256(baseline.read_bytes()).hexdigest()
            builds, available = [], []
            while eligible and len(available) < 2:
                count = 2 - len(available)
                jobs = [pool.submit(deploy_fresh, host, secret, archive, digest,
                                    baseline, baseline_digest, workspace)
                        for host in eligible[:count]]
                eligible = eligible[count:]
                for job in jobs:
                    row = job.result()
                    builds.append(row)
                    if row.get("exit") == 0 and row.get("built"):
                        available.append(row["host"])
        else:
            builds = list(pool.map(lambda host: build(host, secret, workspace, archive, digest), hosts))
            available = [row["host"] for row in builds if row.get("exit") == 0 and row.get("built")]
        mesh_jobs = [pool.submit(run, host, secret, "fullmesh", "cqfix", "127.0.0.1", 0, 30100, workspace)
                     for host in available]
        mesh = [job.result() for job in mesh_jobs]
        clos = []
        if len(available) == 2:
            clos_jobs = [pool.submit(run, host, secret, "clos", "cqfix", available[0], index, 30200, workspace)
                         for index, host in enumerate(available)]
            clos = [job.result() for job in clos_jobs]
    report = {"revision": revision, "baseline": REVISION, "workspace": workspace,
              "builds": builds, "fullmesh": mesh, "clos": clos}
    if fresh:
        report["preflight"] = preflight
    passed = len(mesh) == len(clos) == 2 and all(row.get("remote_exit") == 0 for row in mesh + clos)
    print(json.dumps(report, separators=(",", ":")), file=sys.stdout if passed else sys.stderr)
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
