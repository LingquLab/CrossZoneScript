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
    args = json.loads(parser.parse_args().args_file.read_text())
    host = str(IPv4Address(args["host"]))
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    command = Path(__file__).with_name("qualify.sh").read_text(encoding="utf-8")
    if args.get("read_saved"):
        command = r"""cd "$1"/hccl-qualify-dev0-1 && python3 - <<'PY'
import json
from pathlib import Path
import re

data = Path("run.log").read_text(errors="replace")
rows = []
for line in data.splitlines():
    plain = re.sub(r"[^A-Za-z0-9_.+|()/:%= -]", "", line).strip()
    if len(plain) <= 220 and (re.match(r"8192\s", plain)
            or re.search(r"(?:data_size|check_result|check result|avg time|wrong|errors|rank size|correct)", plain, re.I)):
        rows.append(plain)
cmd = Path("command.txt").read_text()
print(json.dumps({"stage": "saved_hccl_result", "exit": int(Path("exit.txt").read_text()),
                  "two_rank_launch": " -n 2 " in cmd and " -p 2 " in cmd,
                  "aiv_only": " -a aiv_only" in cmd, "table_lines": rows[:8]}))
PY
"""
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
