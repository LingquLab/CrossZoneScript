"""Release the identified reduce_test MPI job before measuring EP16 on .188."""
import argparse
import json
from pathlib import Path
import shlex

import benchmark
import ep16_performance

SOURCE_HOST = "90.90.93.84"

RELEASE = r"""
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import sys
import time

PROC = Path("/proc")
target = str(ipaddress.ip_address(sys.argv[1])).encode()
target_pattern = re.compile(rb'(?:^|@|\s)' + re.escape(target) + rb'(?:$|\s)')
reduce_pattern = re.compile(rb'(?:^|/|\s)reduce_test(?:$|\s)')


def process(pid):
    try:
        name, fields = (PROC / str(pid) / "stat").read_text().rsplit(") ", 1)
        fields = fields.split()
        return name.split("(", 1)[1], fields[0], int(fields[1]), fields[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def argv(pid):
    try:
        return (PROC / str(pid) / "cmdline").read_bytes().split(b'\0')
    except (FileNotFoundError, ProcessLookupError):
        return []


def identify():
    jobs = {}
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        ssh = process(pid)
        if not ssh or ssh[0] != "ssh":
            continue
        command = argv(pid)
        if not any(target_pattern.search(arg) for arg in command):
            continue
        if not any(b"hydra_pmi_proxy" in arg for arg in command):
            continue
        launcher = process(ssh[2])
        if launcher and launcher[0] == "mpirun" and any(reduce_pattern.search(arg) for arg in argv(ssh[2])):
            jobs[ssh[2]] = launcher[3]
    return jobs


def alive(pid, start):
    current = process(pid)
    return current and current[0] == "mpirun" and current[1] != "Z" and current[3] == start


def signal_job(pid, start, sig):
    if not alive(pid, start):
        return False
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return False
    return True


jobs = identify()
assert len(jobs) <= 1, "multiple reduce_test jobs acquire .188"
receipt = dict(identified=len(jobs), term_sent=0, kill_sent=0)
if jobs:
    pid, start = next(iter(jobs.items()))
    receipt["term_sent"] = int(signal_job(pid, start, signal.SIGTERM))
    for _ in range(20):
        if not alive(pid, start):
            break
        time.sleep(0.25)
    receipt["kill_sent"] = int(signal_job(pid, start, signal.SIGKILL))
    for _ in range(20):
        if not alive(pid, start):
            break
        time.sleep(0.25)
    assert not alive(pid, start), "identified reduce_test MPI launcher has not exited"
receipt["remaining"] = len(identify())
print(json.dumps(receipt, separators=(",", ":")))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    target = args["host"]
    assert target == ep16_performance.DEFAULT_HOST
    output = Path(args["destination"])
    assert output.is_absolute()
    output.mkdir(parents=True, exist_ok=True)
    command = shlex.join(["python3", "-", target])
    receipt = json.loads(benchmark.ssh(SOURCE_HOST, command, payload=RELEASE.encode(),
                                       timeout=40, stage="release .188 reduce_test MPI job"))
    (output / "reduce-job-release.json").write_text(json.dumps(receipt), encoding="utf-8")
    assert receipt["remaining"] == 0, "a new reduce_test MPI job has acquired .188"
    result = ep16_performance.run(args)
    result["reduce_job_release"] = receipt
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
