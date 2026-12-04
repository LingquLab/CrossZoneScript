"""Run the installed official two-rank AIV-only HCCL baseline once."""

import argparse
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys

import paramiko

from deploy import LOCAL, REMOTE, connect, password, remote_run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    host = str(IPv4Address(json.loads(parser.parse_args().args_file.read_text())["host"]))
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    command = Path(__file__).with_name("qualify.sh").read_text(encoding="utf-8")
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, stdout, stderr = remote_run(client, ["timeout", "--kill-after=10", "155",
                                                    "bash", "-c", command, "qualify", REMOTE], 168)
    except (OSError, paramiko.SSHException) as exc:
        raise SystemExit(f"ssh={type(exc).__name__}") from None
    (LOCAL / f"hccl-qualify-{host}.log").write_bytes(stdout + b"\n" + stderr)
    report = next((json.loads(line) for line in stdout.decode(errors="replace").splitlines()
                   if line.startswith('{"stage":')), {"stage": "no_summary"})
    print(json.dumps({"host": host, **report, "ssh_exit": rc}, separators=(",", ":")),
          file=sys.stdout if rc == 0 else sys.stderr)
    return int(rc != 0)


if __name__ == "__main__":
    raise SystemExit(main())
