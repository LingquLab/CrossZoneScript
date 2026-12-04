"""Run the documented probe cases over SSH using an existing isolated build."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys

import paramiko

from deploy import LOCAL, REMOTE, REVISION, connect, deploy, password, remote_run
from hashlib import sha256


RUN_SCRIPT = Path(__file__).with_name("run.sh").read_text(encoding="utf-8")
LIMITS = {"fullmesh-smoke": 120, "fullmesh": 1550, "fullmesh-remaining": 1550, "fullmesh-wrap": 420, "fullmesh-wrap-smoke": 120, "fullmesh-wrap-remaining": 330, "clos": 1550}


def run_connected(client, host, mode, label, bootstrap, index, port, workspace):
    limit = LIMITS[mode]
    argv = ["timeout", "--kill-after=10", str(limit), "bash", "-c", RUN_SCRIPT, "probe",
            workspace, mode, f"{label}-{mode}", bootstrap, str(index), str(port)]
    rc, stdout, stderr = remote_run(client, argv, limit + 20)
    (LOCAL / f"run-{label}-{mode}-{host}.log").write_bytes(stdout + b"\n" + stderr)
    try:
        result = json.loads(stdout)
    except ValueError:
        result = {"stage": mode, "reason": "remote_setup_or_launcher_failed"}
    return {"host": host, "remote_exit": rc, **result}


def run(host, secret, mode, label, bootstrap, index, port, workspace=REMOTE):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            return run_connected(client, host, mode, label, bootstrap, index, port, workspace)
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "stage": mode, "error": type(exc).__name__}


def fullmesh(host, secret, label, port):
    reports = []
    for mode, offset in (("fullmesh-smoke", 0), ("fullmesh", 4), ("fullmesh-wrap", 72)):
        report = run(host, secret, mode, label, "127.0.0.1", 0, port + offset)
        reports.append(report)
        if report.get("remote_exit") != 0:
            break
    return reports


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    build_hosts = [str(IPv4Address(host)) for host in args.get("build_hosts", [])]
    mode, port, label = args["mode"], args["port"], args["label"]
    if (not hosts or len(set(hosts + build_hosts)) != len(hosts + build_hosts)
            or mode not in {"fullmesh", "clos", "both"} or (mode in {"clos", "both"} and len(hosts) != 2)
            or not (1024 <= port <= 65000)
            or not (1 <= len(label) <= 24 and label.isascii() and label.isalnum())):
        parser.error("invalid hosts, mode, port, or label")
    for namespace in ("paramiko", "paramiko.transport"):
        logging.getLogger(namespace).disabled = True
    secret = password()
    if (LOCAL / "source-revision").read_text().strip() != REVISION:
        raise SystemExit("source_revision=mismatch")
    archive = LOCAL / "source.tar.gz"
    digest = sha256(archive.read_bytes()).hexdigest() if build_hosts else None
    with ThreadPoolExecutor(max_workers=min(6, len(hosts) + len(build_hosts))) as pool:
        builds = [pool.submit(deploy, host, secret, archive, digest) for host in build_hosts]
        if mode == "fullmesh":
            checks = [pool.submit(fullmesh, host, secret, label, port) for host in hosts]
            results = [report for check in checks for report in check.result()]
        else:
            results = []
            if mode == "both":
                remaining = [pool.submit(run, host, secret, "fullmesh-remaining", label,
                                         "127.0.0.1", 0, port) for host in hosts]
                results.extend(job.result() for job in remaining)
                port += 80
            clos_jobs = [pool.submit(run, host, secret, "clos", label, hosts[0], index, port)
                         for index, host in enumerate(hosts)]
            results.extend(job.result() for job in clos_jobs)
        built = [job.result() for job in builds]
    passed = all(result.get("remote_exit") == 0 for result in results)
    passed &= all(result.get("stage") == "built" and result.get("exit") == 0 for result in built)
    print(json.dumps({"revision": REVISION, "tests": results, "builds": built}, separators=(",", ":")),
          file=sys.stdout if passed else sys.stderr)
    return int(not passed)


if __name__ == "__main__":
    sys.exit(main())
