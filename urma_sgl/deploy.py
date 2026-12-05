"""Upload and build the pinned URMA SGL probe in a private A5 directory."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from ipaddress import IPv4Address
import json
import logging
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

import paramiko

REVISION = "43df90064ec51ea8a4e979c5440d1cc2520e406e"
LOCAL = Path.cwd() / "urma-sgl-43df9006-preflight"
REMOTE = "/var/tmp/tilexr-urma-sgl-0214f5b3-43df9006"
BUILD_SCRIPT = Path(__file__).with_name("build.sh")


def password():
    script = """$ErrorActionPreference = 'Stop'
$path = Join-Path $env:LOCALAPPDATA 'GreenSSH/a5-urma-sgl.ssh.xml'
$credential = Import-Clixml -LiteralPath $path
if ($credential.UserName -cne 'root' -or $credential.Password.Length -eq 0) { exit 4 }
$bytes = [Text.Encoding]::UTF8.GetBytes($credential.GetNetworkCredential().Password)
try { [Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length) }
finally { [Array]::Clear($bytes, 0, $bytes.Length) }
"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, timeout=15,
    )
    if result.returncode or not result.stdout:
        raise SystemExit("credential_file=unreadable_for_bridge_account")
    return result.stdout.decode("utf-8")


def connect(client, host, secret):
    key_dir = Path.home() / ".ssh"
    system_dir = Path(os.environ.get("ProgramData", "C:/ProgramData")) / "ssh"
    for keyfile in (key_dir / "known_hosts", system_dir / "ssh_known_hosts"):
        if keyfile.is_file():
            client.load_system_host_keys(str(keyfile))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(host, username="root", password=secret, look_for_keys=False,
                   allow_agent=False, timeout=8, banner_timeout=8, auth_timeout=8)


def remote_run(client, argv, timeout, *, output_limit=8192):
    stdin, stdout, stderr = client.exec_command(shlex.join(argv), timeout=timeout)
    stdin.close()
    output = stdout.read(output_limit)
    errors = stderr.read(8192)
    return stdout.channel.recv_exit_status(), output, errors


def deploy(host, secret, archive, digest):
    stage = "ssh"
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            stage = "create_workspace"
            rc, _, _ = remote_run(client, ["mkdir", "-m", "700", "--", REMOTE], 15)
            if rc:
                return {"host": host, "stage": stage, "exit": rc}
            stage = "upload"
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(45)
                sftp.put(str(archive), f"{REMOTE}/source.tar.gz")
                sftp.put(str(BUILD_SCRIPT), f"{REMOTE}/build.sh")
            stage = "build"
            rc, output, errors = remote_run(
                client, ["timeout", "--kill-after=10", "540", "bash", f"{REMOTE}/build.sh", REMOTE, digest], 560,
            )
            (LOCAL / f"build-{host}.log").write_bytes(output + b"\n" + errors)
            lines = output.decode(errors="replace").splitlines()
            stages = [line for line in lines if re.fullmatch(r"stage=[a-z_]+(?: exit=[0-9]+)?", line)]
            cann = next((line[5:] for line in lines if re.fullmatch(r"cann=[A-Za-z0-9_.-]+", line)), None)
            result = {"host": host, "stage": stages[-1].split()[0][6:] if stages else stage, "exit": rc}
            if cann:
                result["cann"] = cann
            return result
    except (OSError, paramiko.SSHException) as exc:
        return {"host": host, "stage": stage, "error": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = args["hosts"]
    if not isinstance(hosts, list) or not 1 <= len(hosts) <= 8 or len(set(hosts)) != len(hosts):
        parser.error("select one to eight distinct hosts")
    hosts = [str(IPv4Address(host)) for host in hosts]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    archive = LOCAL / "source.tar.gz"
    if (LOCAL / "source-revision").read_text().strip() != REVISION:
        raise SystemExit("source_revision=mismatch")
    with archive.open("rb") as stream:
        checksum = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
        digest = checksum.hexdigest()
    secret = password()
    with ThreadPoolExecutor(max_workers=min(len(hosts), 4)) as pool:
        reports = list(pool.map(lambda host: deploy(host, secret, archive, digest), hosts))
    ok = all(row.get("stage") == "built" and row.get("exit") == 0 for row in reports)
    print(json.dumps({"revision": REVISION, "workspace": REMOTE, "hosts": reports}),
          file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
