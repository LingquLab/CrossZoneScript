"""构建 10+10 轮批处理 Host，复用已验证的设备 ELF 和 SDK。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys

import grouped_write_batch_build as previous
import grouped_write_expanded as expanded
from deploy import password
import selected_matrix as runner


PIN = "aeadab3f6c46abcf8ebbf70a51eb40591886996d"
JOB = previous.JOB + "-10round"
STAGE = Path.cwd() / "urma-64clos-batch-build-aeadab3"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert len(hosts) == len(set(hosts)) == 8
    for name in ("paramiko", "paramiko.transport"):
        logging.getLogger(name).disabled = True
    STAGE.mkdir(exist_ok=True)
    assert (previous.STAGE / "source/.git/tilexr-pinned").read_text().strip() == previous.PIN
    base_digest = runner.checksum(previous.STAGE / "source.tar.gz")
    expanded.BASE_JOB, expanded.JOB, expanded.STAGE = previous.JOB, JOB, STAGE
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    archive, digest = runner.bundle(hosts[0], lambda source, bootstrap: None)
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(runner.execute, host, secret, expanded.prepare_node,
                            index, archive, digest, base_digest) for index, host in enumerate(hosts)]
        rows = [job.result() for job in jobs]
    summary = {"pin": PIN, "built": sum(row.get("exit") == 0 for row in rows),
               "nodes": [row.get("stage", row.get("error", "unknown")) for row in rows]}
    ok = summary["built"] == len(hosts)
    print(json.dumps(summary, separators=(",", ":")), file=sys.stdout if ok else sys.stderr)
    return int(not ok)


if __name__ == "__main__":
    raise SystemExit(main())
