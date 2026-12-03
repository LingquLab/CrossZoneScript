"""Check SSH, toolchain and NPU occupancy for the requested EP16 pair."""

from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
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


def probe(host, credential):
    report = {"host": host}
    stage = "known_hosts"
    try:
        with paramiko.SSHClient() as client:
            known_hosts = paramiko.HostKeys(str(Path.home() / ".ssh" / "known_hosts"))
            keys = known_hosts.lookup(host)
            key = keys and keys.get("ssh-ed25519")
            fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=") if key else None
            if key is None:
                return {**report, "status": "host_key_missing"}
            if fingerprint != HOSTS[host]:
                return {**report, "status": "host_key_mismatched"}
            client.get_host_keys().add(host, key.get_name(), key)
            client.set_missing_host_key_policy(paramiko.RejectPolicy())
            stage = "connect"
            client.connect(host, username=credential["username"], password=credential["password"],
                           allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=10)
            stage = "remote_probe"
            command = "bash -c " + shlex.quote(PROBE)
            stdin, stdout, stderr = client.exec_command(command, timeout=20)
            stdin.close()
            lines = stdout.read(8192).decode().splitlines()
            errors = stderr.read(8192)
            if stdout.channel.recv_exit_status() or errors:
                return {**report, "status": "probe_failed"}
        devices, tools, cann, rootinfo = {}, {}, [], False
        for line in lines:
            fields = line.split()
            if len(fields) == 3 and fields[0] == "device":
                devices[fields[1]] = fields[2]
            elif len(fields) == 3 and fields[0] == "tool":
                tools[fields[1]] = fields[2] == "yes"
            elif len(fields) == 2 and fields[0] == "cann":
                cann.append(fields[1])
            elif fields == ["rootinfo", "yes"]:
                rootinfo = True
        return {**report, "status": "connected", "devices": dict(sorted(devices.items())),
                "tools": tools, "cann": cann, "rootinfo": rootinfo}
    except (OSError, KeyError, ValueError, paramiko.SSHException) as error:
        return {**report, "status": type(error).__name__, "stage": stage,
                "errno": getattr(error, "errno", None), "winerror": getattr(error, "winerror", None)}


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
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(probe, host, credentials.get(host, {})) for host in HOSTS]
        results = [job.result() for job in jobs]
    failed = any(row["status"] != "connected" for row in results)
    print(json.dumps(results, separators=(",", ":")), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
