"""构建双 hidden 的 5+5 轮 Host，复用扩展版 SDK 和设备 ELF。"""

import argparse
import json
import logging
from pathlib import Path
import sys
import time

import grouped_write_expanded as expanded
import grouped_write_pair as pair
import grouped_write_sweep as sweep
from deploy import password


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = args["hosts"]
    assert len(hosts) == len(set(hosts)) == 8
    deadline = time.monotonic() + args["budget_seconds"]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    pair.STAGE.mkdir(exist_ok=True)
    assert (expanded.STAGE / "source/.git/tilexr-pinned").read_text().strip() == expanded.PIN
    base_digest = sweep.runner.checksum(expanded.STAGE / "source.tar.gz")
    expanded.BASE_JOB, expanded.JOB, expanded.STAGE = expanded.JOB, pair.JOB, pair.STAGE
    sweep.runner.PIN, sweep.runner.STAGE, sweep.runner.JOB = pair.PIN, pair.STAGE, pair.JOB
    archive, digest = sweep.runner.bundle(hosts[0], lambda source, bootstrap: None)
    secret = password()
    results = []
    for index, host in enumerate(hosts):
        if time.monotonic() + 280 >= deadline:
            break
        result = sweep.runner.execute(host, secret, expanded.prepare_node, index, archive, digest, base_digest)
        results.append(result)
        sweep.runner.event(stage="host_build", node=index, result=result)
    summary = {"built": sum(row.get("exit") == 0 for row in results),
               "nodes": [row.get("stage", row.get("error", "unknown")) for row in results]}
    if summary["built"] != len(hosts):
        print(json.dumps(summary, separators=(",", ":")), file=sys.stderr)
        return 1
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
