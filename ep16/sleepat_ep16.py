"""Build the pinned SleepAt candidate and run it on the original EP16 pair."""
import hashlib
import json
import logging
import os
from pathlib import Path
import shlex
import sys
import time
import uuid

import paramiko

from deploy import REMOTE_ROOT, connect, run, stage_host
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS
from launch_legacy import EP16, INPUTS, ROUTES_SHA256, remote_argv, setup_peer
from resume_deploy import FIRST, SECOND
from source_bundle import prepare

ROOT = Path(__file__).resolve().parent
REVISION = "24ef327cc291324c736ecff129b110486c7bc0e6"
BRANCH = "codex/ep16-sleepat-38891165"
CHECK_ENV = r"""
set -eo pipefail
test -r /usr/local/Ascend/cann-9.2.0/set_env.sh
grep -Eiq '^version[[:space:]]*=[[:space:]]*26[.]2[.]0[.]b021[[:space:]]*$' /usr/local/Ascend/driver/version.info
cmp -- "$1/ep16.hostfile" "$2/ep16.hostfile"
cmp -- "$1/hostnames.json" "$2/hostnames.json"
cmp -- "$1/udma-rootinfo-clos.json" "$2/udma-rootinfo-clos.json"
"""
CHECK_IDLE = r"""
set -eo pipefail
LC_ALL=C python3 - <<'PY'
import concurrent.futures
import re
import subprocess
import sys

def check(device):
    result = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                            capture_output=True, text=True, timeout=8, check=True)
    if re.search(r"Process id\s*:", result.stdout):
        return device
    if not re.search(rf"NPU ID\s*:\s*{device}(?:\s|$)", result.stdout):
        raise ValueError(f"unrecognized occupancy for NPU {device}")
    return None

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    busy = [device for device in pool.map(check, range(8)) if device is not None]
print("busy=" + ",".join(map(str, busy)))
PY
"""


def report(stage, evidence=None):
    print(json.dumps({"stage": stage, "evidence": evidence}), file=sys.stderr)
    return 1


def main(revision=REVISION, branch=BRANCH, comparison=(), dependency_source=None):
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    credentials_path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(credentials_path.read_bytes(), encrypt=False))
    for host, peer in ((FIRST, SECOND), (SECOND, FIRST)):
        try:
            client = connect(host, credentials[host])
            break
        except (OSError, paramiko.SSHException):
            continue
    else:
        return report("connect")

    with client:
        stage = Path.cwd() / f"sleepat-{revision[:7]}-{uuid.uuid4().hex[:10]}"
        stage.mkdir()
        support = tuple(ROOT / name for name in ("hydra_launch.py", "run_suite.py", "run_sleepat_bench.py"))
        archive, status = prepare(ROOT / "build.sh", stage, revision=revision, branch=branch,
                                  support=support, dependency_source=dependency_source)
        if archive is None:
            return report("prepare_candidate", status)
        deployment = f"{REMOTE_ROOT}/{stage.name}"
        digest = hashlib.sha256(archive).hexdigest()
        local = stage_host(host, None, archive, digest, deployment, connection=client)
        if local["status"] != "built":
            return report("build", local)
        status, output = setup_peer(client, host, peer, deployment, digest)
        peer_hash = next((line for line in output.splitlines() if line.startswith("binary_sha256=")), None)
        if status or not peer_hash or peer_hash not in local["output"]:
            return report("peer_build", {"exit": status, "deployment": deployment,
                                         "lines": output.splitlines()[-10:]})

        copy = shlex.join(["bash", "-c", INPUTS, "--", deployment, DEPLOYMENT, EP16, ROUTES_SHA256])
        verify = shlex.join(["bash", "-c", CHECK_ENV, "--", deployment, DEPLOYMENT])
        for target in (FIRST, SECOND):
            status, output = run(client, remote_argv(host, target, f"{copy} && {verify}"), 40)
            if status:
                return report("verify_inputs", {"host": target, "exit": status, "deployment": deployment,
                                                "lines": output.splitlines()[-6:]})

        idle = shlex.join(["bash", "-c", CHECK_IDLE])
        deadline = time.monotonic() + 120
        while True:
            busy = {}
            for target in (FIRST, SECOND):
                status, output = run(client, remote_argv(host, target, idle), 16)
                devices = next((line.partition("=")[2] for line in output.splitlines()
                                if line.startswith("busy=")), None)
                if status or devices is None:
                    return report("verify_occupancy", {"host": target, "exit": status,
                                                        "deployment": deployment})
                if devices:
                    busy[target] = devices
            if not busy:
                break
            if time.monotonic() >= deadline:
                return report("npu_busy", {"devices": busy, "deployment": deployment})
            time.sleep(5)

        argv = ["timeout", "-k", "20s", "7140s", "python3", f"{deployment}/run_sleepat_bench.py",
                *([revision, *comparison] if comparison else [])]
        status, output = run(client, remote_argv(host, FIRST, shlex.join(argv)), 7170)
        if status:
            return report("benchmark", {"exit": status, "deployment": deployment, "tail": output[-2300:]})
        lines = [line for line in output.splitlines() if line.startswith("{")]
        if not lines:
            return report("verify_results", {"deployment": deployment})
        result = json.loads(lines[-1])
        if result["revision"] != revision or result["route_sha256"] != ROUTES_SHA256:
            return report("verify_results", {"deployment": deployment, "output": result["output"]})
        if result["binary_sha256"] != peer_hash.partition("=")[2]:
            return report("verify_binary", {"deployment": deployment, "output": result["output"]})
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, RuntimeError, paramiko.SSHException) as error:
        raise SystemExit(report("execution_error", {"error": type(error).__name__}))
