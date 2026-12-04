"""Read retained environment and runtime evidence for the original probe run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys

import paramiko
from deploy import REMOTE, REVISION, connect, password, remote_run

REMOTE_SCRIPT = r"""
import glob
import json
import os
from pathlib import Path
import re
import shutil
import sys

job = Path(sys.argv[1])
smoke = job / "a5precancheck-fullmesh-smoke"
case = smoke / "fullmesh-read-simt-sge1-sq0-wrap0"
rank_codes = []
for log in sorted(case.glob("rank*.log")):
    text = log.read_text(errors="replace")
    rank_codes.extend([list(map(int, match)) for match in re.findall(
        r"CQE error/timeout rank=(\d+) ordinal=(\d+) status_substatus=(\d+)", text)])
errors = {"aiv_exception": r"AIV.{0,60}exception|exception.{0,60}AIV|507035",
          "memory_fault": r"illegal.{0,30}address|memory.{0,30}fault|DDR ECC",
          "driver_error": r"\[ERROR\].{0,160}(hal|drv|hccs)"}
runtime_signals = set()
log_count = 0
for log in list(smoke.glob("**/plog*.log"))[:24]:
    log_count += 1
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 65536))
        text = stream.read(65536).decode(errors="replace")
    runtime_signals.update(name for name, pattern in errors.items() if re.search(pattern, text, re.I))
toolkit = Path((job / "cann-path.txt").read_text().strip()).resolve().parent
candidates = [toolkit / "tools/hccl_test/bin/all_reduce_test",
              toolkit / "tools/hccl_test/all_reduce_test"]
candidates.extend(Path(path) for path in
                  glob.glob("/usr/local/Ascend/*/tools/hccl_test/bin/all_reduce_test"))
binary = [path for path in candidates if path.is_file() and os.access(path, os.X_OK)]
pattern = re.compile(r"(?:hccl.{0,35}(?:identity|qualif|aiv|correct)|qualification-reuse)", re.I)
records = []
for base in (Path("/var/tmp"), Path("/tmp"), Path.home()):
    for entry in list(base.glob("*"))[:250]:
        if not re.search(r"tilexr|hccl|unitest|qualification", entry.name, re.I):
            continue
        for directory in (entry, entry / "logs", entry / "evidence"):
            if directory.is_dir():
                records.extend(file for file in list(directory.glob("*"))[:120]
                               if file.is_file() and pattern.search(file.name))
identity = {"two_devices": r"\[0,\s*1\]|0[ ,]+1(?:\D|$)",
            "toolkit92": r"(?:CANN|cann[-/]).{0,12}9\.2\.0",
            "aiv": r"aiv_only|AIV.only"}
matched = 0
for record in set(records):
    with record.open("rb") as stream:
        data = stream.read(32768).decode(errors="replace")
    matched += all(re.search(rx, data, re.I) for rx in identity.values())
print(json.dumps({"rank_cqes": rank_codes, "plog_files": log_count,
                  "runtime_signals": sorted(runtime_signals), "hccl_binary": bool(binary or shutil.which("all_reduce_test")),
                  "mpirun": bool(shutil.which("mpirun")), "qualification_records": len(set(records)),
                  "candidate_identity_records": matched}, separators=(",", ":")))
"""


def check(host, secret):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            rc, stdout, _ = remote_run(client, ["timeout", "30", "python3", "-c",
                                               REMOTE_SCRIPT, REMOTE], 38)
            return {"host": host, "exit": rc, **(json.loads(stdout) if rc == 0 else {})}
    except (OSError, ValueError, paramiko.SSHException) as exc:
        return {"host": host, "error": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    hosts = [str(IPv4Address(host)) for host in
             json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))["hosts"]]
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda host: check(host, secret), hosts))
    ok = all(row.get("exit") == 0 and len(row.get("rank_cqes", [])) == 2 for row in rows)
    print(json.dumps({"revision": REVISION, "hosts": rows}, separators=(",", ":")),
          file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
