"""读取已保存的批处理编译日志，仅回传首条编译诊断。"""

import argparse
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys

from deploy import password, remote_run
from grouped_write_batch_0f07cdb_build import JOB
import selected_matrix as runner


def read_error(client):
    command = ["timeout", "10", "bash", "-c",
               r'''cd "$1" && LC_ALL=C grep -a -m 2 -E '(^|: )(fatal error|error):|undefined reference|^CMake Error' build.log''',
               "diagnose", JOB]
    rc, output, _ = remote_run(client, command, 15)
    errors = [line.replace(JOB + "/source/", "")[:320]
              for line in output.decode("utf-8", errors="replace").splitlines()[:2]]
    return {"exit": rc, "errors": errors}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert 1 <= len(hosts) <= 2
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    secret = password()
    rows = [runner.execute(host, secret, read_error) for host in hosts]
    ok = any(row.get("errors") for row in rows)
    print(json.dumps(rows, separators=(",", ":")), file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
