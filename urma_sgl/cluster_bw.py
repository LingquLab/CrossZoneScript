"""Stage the pinned bandwidth benchmark on all eight A5 nodes and run bounded matrices."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
from ipaddress import IPv4Address
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time

import paramiko

from deploy import LOCAL, connect, password, remote_run

PIN = "84aadffbbf1dceeb5a318094096be59fe9e9b1f0"
BRANCH = "codex/urma-sgl-bw-84aadffb"
STAGE = Path.cwd() / "urma-bw-84aadffb"
JOB = "/var/tmp/tilexr-urma-bw-0214f5b3-84aadffb"
DEPENDENCIES = ("3rdparty/spdlog", "3rdparty/picojson")
RUNNER = Path(__file__).with_name("cluster_bw.sh")
BUILD = Path(__file__).with_name("build.sh")

OCCUPANCY = r"""
export LC_ALL=C
for dev in 0 1 2 3 4 5 6 7; do
    (
        state=unknown
        if usage=$(timeout 5 npu-smi info -t proc-mem -i "$dev" 2>/dev/null); then
            if grep -Eq 'Process [Ii][Dd][[:space:]]*:' <<< "$usage"; then state=busy
            elif grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$dev([[:space:]]|$)|No running processes found" <<< "$usage"; then state=idle; fi
        fi
        printf 'device %s %s\n' "$dev" "$state"
    ) &
done
wait
"""


def source_bundle():
    STAGE.mkdir(exist_ok=True)
    archive = STAGE / "source.tar.gz"
    manifest = STAGE / "bundle-sha256.txt"
    if archive.is_file() and manifest.is_file():
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest == manifest.read_text().strip():
            return archive, digest
    clone = STAGE / "source"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")

    def git(repo, *arguments, limit=40):
        try:
            return subprocess.run(["git", "-C", str(repo), *arguments], env=env, capture_output=True,
                                  check=True, timeout=limit).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise SystemExit(f"source_download={type(exc).__name__}") from None

    if not (clone / ".git").is_dir():
        git(STAGE, "clone", "--depth", "1", "--branch", BRANCH, "https://github.com/LingquLab/TileXR.git",
            str(clone), limit=95)
    if git(clone, "rev-parse", "HEAD").decode().strip() != PIN:
        raise SystemExit("source_download=revision_mismatch")
    entries = [(clone, PIN, "source")]
    for dep in DEPENDENCIES:
        checkout = LOCAL / "source" / dep
        pin = git(clone, "rev-parse", PIN + ":" + dep).decode().strip()
        if git(checkout, "rev-parse", "HEAD").decode().strip() != pin:
            raise SystemExit("source_download=retained_dependency_mismatch")
        entries.append((checkout, pin, f"source/{dep}"))
    temporary = archive.with_suffix(".partial")
    with tarfile.open(temporary, "w:gz", compresslevel=4) as out:
        for repo, pin, prefix in entries:
            data = git(repo, "archive", "--format=tar", f"--prefix={prefix}/", pin)
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as stream:
                for member in stream:
                    if member.isfile():
                        out.addfile(member, stream.extractfile(member))
                    elif not member.isdir():
                        raise SystemExit("source_download=unsupported_archive_entry")
    os.replace(temporary, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    manifest.write_text(digest + "\n", encoding="ascii")
    return archive, digest


def connect_host(stack, host, secret):
    try:
        client = stack.enter_context(paramiko.SSHClient())
        connect(client, host, secret)
        client.get_transport().set_keepalive(20)
        return client, {"host": host, "ssh": "ok"}
    except (OSError, paramiko.SSHException) as exc:
        return None, {"host": host, "ssh": type(exc).__name__}


def valid_artifacts(client, digest):
    shell = r'test "$(cat "$1/archive-sha256.txt" 2>/dev/null)" = "$2" && test -x "$1/build/urma_sgl/urma_bench" && test -s "$1/build/urma_sgl/urma_coalesce_kernel.o"'
    rc, _, _ = remote_run(client, ["bash", "-c", shell, "inspect", JOB, digest], 12)
    return rc == 0


def prepare(host, client, archive, digest):
    stage = "inspect"
    try:
        if valid_artifacts(client, digest):
            return {"host": host, "stage": "built_existing"}
        stage = "workspace"
        rc, _, _ = remote_run(client, ["mkdir", "-m", "700", "--", JOB], 12)
        if rc:
            return {"host": host, "stage": stage, "exit": rc}
        stage = "upload"
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(45)
            for path, filename in ((archive, "source.tar.gz"), (BUILD, "build.sh"), (RUNNER, "cluster_bw.sh")):
                sftp.put(str(path), JOB + "/" + filename)
        stage = "build"
        rc, output, errors = remote_run(client, ["timeout", "--kill-after=10", "510", "bash",
                                                JOB + "/cluster_bw.sh", "build", JOB, digest], 530)
        (STAGE / f"build-{host}.log").write_bytes(output + b"\n" + errors)
        lines = output.decode(errors="replace").splitlines()
        stages = [line for line in lines if re.fullmatch(r"stage=[a-z_]+(?: exit=\d+)?", line)]
        return {"host": host, "stage": "built" if rc == 0 and "stage=built_benchmark" in lines
                else stages[-1] if stages else stage, "exit": rc}
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "stage": stage, "error": type(exc).__name__}


def occupancy(host, client):
    try:
        rc, output, _ = remote_run(client, ["timeout", "12", "bash", "-c", OCCUPANCY], 17)
        devices = {int(index): state for index, state in re.findall(
            r"(?m)^device ([0-7]) (busy|idle|unknown)$", output.decode(errors="replace"))} if not rc else {}
    except (OSError, paramiko.SSHException):
        devices = {}
    return {"host": host,
            **{state: [dev for dev in range(8) if devices.get(dev, "unknown") == state]
               for state in ("idle", "busy", "unknown")}}


def benchmark(host, client, index, bootstrap, digest, label, port, smoke, bs):
    limit = 700 if smoke else 9000
    options = ["--nodes", "8", "--node-index", str(index), "--comm-ip", bootstrap,
               "--port", str(port), "--timeout", "100", "--bs",
               *(["256"] if smoke else [str(bs)])]
    if smoke:
        options += ["--builders", "simt", "--packs", "4", "--batches", "16"]
    script = RUNNER.read_text(encoding="utf-8")
    expected = 6 if smoke else 288
    try:
        rc, output, errors = remote_run(client, ["timeout", "--kill-after=15", str(limit), "bash", "-c", script,
                                                "run", "measure", JOB, digest, label, str(index), str(expected), *options],
                                        limit + 25)
        (STAGE / f"{label}-{index}.log").write_bytes(output + b"\n" + errors)
        return {"host": host, "remote_exit": rc, **(json.loads(output) if output else {"stage": "launcher"})}
    except (OSError, ValueError, paramiko.SSHException) as exc:
        return {"host": host, "stage": "measurement", "error": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    mode = args["mode"]
    if len(hosts) != 8 or len(set(hosts)) != 8 or mode not in {"smoke", "matrix"}:
        parser.error("require eight distinct A5 hosts")
    if mode == "matrix" and args.get("bs") not in (256, 512, 1024):
        parser.error("select one supported batch size")
    if not re.fullmatch(r"[a-z0-9-]{1,35}", args["label"]) or not 1024 <= args["port"] <= 64000:
        parser.error("invalid artifact label or bootstrap port")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    archive, digest = source_bundle()
    report = {"revision": PIN, "workspace": JOB}
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=8) as pool:
        connections = [pool.submit(connect_host, stack, host, secret) for host in hosts]
        sessions = [future.result() for future in connections]
        clients = [client for client, _ in sessions]
        unreachable = [status for client, status in sessions if client is None]
        if unreachable:
            report["unreachable"] = unreachable
        build_jobs = [pool.submit(prepare, host, client, archive, digest)
                      for host, client in zip(hosts, clients) if client is not None]
        builds = [job.result() for job in build_jobs]
        report["builds"] = builds
        if len(builds) == 8 and all(row["stage"] in ("built", "built_existing") for row in builds):
            def inspect():
                jobs = [pool.submit(occupancy, host, client) for host, client in zip(hosts, clients)]
                return [job.result() for job in jobs]
            current = inspect()
            wait_until = time.monotonic() + 90
            while any(row["busy"] for row in current) and not any(row["unknown"] for row in current) and time.monotonic() < wait_until:
                time.sleep(5)
                current = inspect()
            unavailable = [row for row in current if len(row["idle"]) != 8]
            if unavailable:
                report["devices_unavailable"] = unavailable
            else:
                jobs = [pool.submit(benchmark, host, client, index, hosts[0], digest,
                                    args["label"], args["port"], mode == "smoke", args.get("bs"))
                        for index, (host, client) in enumerate(zip(hosts, clients))]
                report["benchmarks"] = [job.result() for job in jobs]
    passed = "benchmarks" in report and all(row.get("remote_exit") == 0 for row in report["benchmarks"])
    (STAGE / f'{args["label"]}-summary.json').write_text(json.dumps(report), encoding="utf-8")
    if not passed and len(json.dumps(report)) > 2500:
        for row in report.get("benchmarks", []):
            row.pop("peaks", None)
            row.pop("failed_cases", None)
    print(json.dumps(report, separators=(",", ":")), file=sys.stdout if passed else sys.stderr)
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
