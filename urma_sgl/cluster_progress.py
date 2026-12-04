"""Read progress from an in-flight eight-node bandwidth run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import re

import paramiko

from cluster_bw import JOB, PIN
from deploy import connect, password, remote_run

STATUS = r"""
import json
from pathlib import Path
import subprocess
import sys

job, label, index = sys.argv[1:]
root = Path(job) / label
rows = []
for path in root.glob(f"*/node{index}.json"):
    try:
        rows.append(json.loads(path.read_text()))
    except (OSError, ValueError):
        continue
argv = subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True, timeout=4).stdout
active = any(line.split()[:2] == ["python3", "source/tools/urma_coalesce_bench/run.py"]
             and "--output " + label + " " in line for line in argv.splitlines())
print(json.dumps({"node_index": int(index), "directory_created": root.is_dir(),
                  "launcher_running": active, "completed": len(rows),
                  "passed": sum(row.get("passed") is True for row in rows),
                  "failed": sum(row.get("passed") is False for row in rows)}))
"""


def inspect(host, index, label, secret):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, output, _ = remote_run(client, ["timeout", "12", "python3", "-c", STATUS,
                                                JOB, label, str(index)], 16)
            return {"host": host, **(json.loads(output) if not rc else {"exit": rc})}
    except (OSError, ValueError, paramiko.SSHException) as exc:
        return {"host": host, "error": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [(str(IPv4Address(host)), index) for host, index in args["nodes"]]
    label = args["label"]
    if (not hosts or any(not 0 <= index < 8 for _, index in hosts)
            or not re.fullmatch(r"[a-z0-9-]{1,35}", label)):
        parser.error("invalid nodes or result label")
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
        reports = list(pool.map(lambda pair: inspect(*pair, label, secret), hosts))
    print(json.dumps({"revision": PIN, "label": label, "nodes": reports}))


if __name__ == "__main__":
    main()
