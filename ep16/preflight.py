"""Check SSH, toolchain and NPU occupancy for the requested EP16 pair."""

from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from dpapi import dpapi_transform

HOSTS = {
    "141.62.19.18": "DtpzUV6m0oM+/xgm+aAUJ1MjPJB9iHxDx7ouA2XSsr4",
    "141.62.19.63": "XiHlF/HtlytKVuCaP+14agizL7+k9m1nbgZGVP3/k+c",
}

PROBE = r"""
for tool in python3 git cmake mpirun npu-smi ssh timeout; do
    if command -v "$tool" >/dev/null 2>&1; then printf 'tool %s yes\n' "$tool"
    else printf 'tool %s no\n' "$tool"
    fi
done
for env in /usr/local/Ascend/cann*/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do
    if [ -f "$env" ]; then printf 'cann %s\n' "$env"; fi
done
if [ "$(id -u)" = 0 ]; then printf 'root yes\n'; else printf 'root no\n'; fi
if command -v findmnt >/dev/null 2>&1; then
    printf 'homefs %s\n' "$(findmnt -n -o FSTYPE -T "$HOME" 2>/dev/null)"
    printf 'tmpfs %s\n' "$(findmnt -n -o FSTYPE -T /tmp 2>/dev/null)"
fi
if command -v mpirun >/dev/null 2>&1; then
    version=$(timeout 5 mpirun --version 2>/dev/null | head -n1)
    printf 'mpi %s\n' "$version"
fi
if [ -r "${TILEXR_UDMA_ROOTINFO_PATH:-/etc/hccl_rootinfo.json}" ]; then
    printf 'rootinfo yes\n'
else
    printf 'rootinfo no\n'
fi
for device in 0 1 2 3 4 5 6 7; do
    (
        state=unknown
        if output=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$device" 2>/dev/null); then
            if grep -Eq 'Process id[[:space:]]*:' <<<"$output"; then state=busy
            elif grep -Eq "NPU ID[[:space:]]*:[[:space:]]*${device}([[:space:]]|$)" <<<"$output"; then state=idle
            fi
        fi
        printf 'device %s %s\n' "$device" "$state"
    ) &
done
wait
"""


class HostKeyMismatch(paramiko.SSHException):
    pass


class PinnedHostKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        digest = hashlib.sha256(key.asbytes()).digest()
        fingerprint = base64.b64encode(digest).decode("ascii").rstrip("=")
        if key.get_name() != "ssh-ed25519" or not hmac.compare_digest(fingerprint, HOSTS[hostname]):
            raise HostKeyMismatch("ED25519 fingerprint does not match the deployment inventory")


def ed25519_transport(sock, **options):
    transport = paramiko.Transport(sock, **options)
    transport.get_security_options().key_types = ("ssh-ed25519",)
    return transport


def probe(host, credential, authenticated_keys):
    report = {"host": host}
    stage = "connect"
    try:
        with paramiko.SSHClient() as client:
            client.set_missing_host_key_policy(PinnedHostKey())
            client.connect(host, username=credential["username"], password=credential["password"],
                           allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=10,
                           transport_factory=ed25519_transport)
            authenticated_keys[host] = client.get_transport().get_remote_server_key()
            stage = "remote_probe"
            command = "bash -c " + shlex.quote(PROBE)
            stdin, stdout, stderr = client.exec_command(command, timeout=20)
            stdin.close()
            lines = stdout.read(8192).decode().splitlines()
            errors = stderr.read(8192)
            if stdout.channel.recv_exit_status() or errors:
                return {**report, "status": "probe_failed"}
        devices, tools, cann, platform = {}, {}, [], {}
        for line in lines:
            fields = line.split()
            if len(fields) == 3 and fields[0] == "device":
                devices[fields[1]] = fields[2]
            elif len(fields) == 3 and fields[0] == "tool":
                tools[fields[1]] = fields[2] == "yes"
            elif len(fields) == 2 and fields[0] == "cann":
                cann.append(fields[1])
            elif len(fields) >= 2 and fields[0] in {"root", "rootinfo", "homefs", "tmpfs", "mpi"}:
                platform[fields[0]] = " ".join(fields[1:])
        return {**report, "status": "connected", "devices": dict(sorted(devices.items())),
                "tools": tools, "cann": cann, "platform": platform}
    except (OSError, KeyError, ValueError, paramiko.SSHException) as error:
        return {**report, "status": type(error).__name__, "stage": stage,
                "errno": getattr(error, "errno", None), "winerror": getattr(error, "winerror", None)}


def save_known_hosts(authenticated_keys):
    path = Path.home() / ".ssh" / "known_hosts"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = paramiko.HostKeys(str(path)) if path.exists() else paramiko.HostKeys()
    statuses = {}
    lines = []
    for host, key in sorted(authenticated_keys.items()):
        entries = existing.lookup(host)
        if entries and key.get_name() in entries:
            statuses[host] = "present" if existing.check(host, key) else "existing_key_mismatch"
            continue
        lines.append(f"{host} {key.get_name()} {key.get_base64()}\n")
        statuses[host] = "added"
    if lines:
        with path.open("a+b") as stream:
            if stream.tell():
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    stream.write(b"\n")
            stream.write("".join(lines).encode("ascii"))
        updated = paramiko.HostKeys(str(path))
        for host, key in authenticated_keys.items():
            if statuses[host] == "added" and not updated.check(host, key):
                statuses[host] = "verification_failed"
    return statuses


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    try:
        path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
        credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
    except (OSError, KeyError, ValueError) as error:
        print(json.dumps({"credential_store": type(error).__name__,
                          "winerror": getattr(error, "winerror", None)}), file=sys.stderr)
        return 1
    authenticated_keys = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(probe, host, credentials.get(host, {}), authenticated_keys) for host in HOSTS]
        results = [job.result() for job in jobs]
    try:
        known_hosts = save_known_hosts(authenticated_keys) if authenticated_keys else {}
    except (OSError, ValueError, paramiko.SSHException) as error:
        known_hosts = {host: type(error).__name__ for host in authenticated_keys}
    for row in results:
        row["known_hosts"] = known_hosts.get(row["host"], "no_authenticated_key")
    failed = any(row["status"] != "connected" or row["known_hosts"] not in {"added", "present"} for row in results)
    print(json.dumps(results, separators=(",", ":")), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
