"""首批 WRITE 等待空闲时预编译扩展 hidden 的 Host 程序。"""

import argparse
import json
import logging
from pathlib import Path
import sys
import time

import grouped_write_expanded as expanded
import grouped_write_sweep as sweep
from deploy import password


FIRST_STAGE = Path.cwd() / "urma-64clos-write-existing"
FIRST_RECEIPT = Path("runs/urma-write-existing-68f83e1f/1/execution/execution.json")


def first_status():
    path = FIRST_STAGE / "checkpoint.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    log = FIRST_STAGE / "progress.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
    last = json.loads(lines[-1]) if lines else {}
    receipt = json.loads(FIRST_RECEIPT.read_text(encoding="utf-8")) if FIRST_RECEIPT.is_file() else {}
    return {
        "stage": last.get("stage", "preparing"),
        "hidden": last.get("hidden"),
        "idle_nodes": last.get("idle"),
        "finished_hidden": list(state.get("finished", {})),
        "pending": state.get("pending"),
        "execution": receipt.get("status"),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = args["hosts"]
    assert len(hosts) == len(set(hosts)) == 8
    deadline = time.monotonic() + args["budget_seconds"]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    expanded.STAGE.mkdir(exist_ok=True)
    sweep.runner.PIN, sweep.runner.STAGE, sweep.runner.JOB = expanded.PIN, expanded.STAGE, expanded.JOB
    print(json.dumps({"first": first_status()}, separators=(",", ":")), flush=True)
    assert (expanded.BASE_STAGE / "source/.git/tilexr-pinned").read_text().strip() == expanded.BASE_PIN
    fallback_digest = sweep.runner.checksum(expanded.BASE_STAGE / "source.tar.gz")
    archive, digest = sweep.runner.bundle(hosts[0], lambda source, bootstrap: None)
    secret = password()
    results = []
    for index, host in enumerate(hosts):
        while time.monotonic() + 280 < deadline:
            current = first_status()
            if not current["pending"] or current["execution"] in ("EXITED", "CANCELLED"):
                break
            time.sleep(5)
        else:
            break
        result = sweep.runner.execute(host, secret, expanded.prepare_node, index, archive, digest, fallback_digest)
        results.append(result)
        sweep.runner.event(stage="host_build", node=index, result=result)
    summary = {"first": first_status(), "built": sum(x.get("exit") == 0 for x in results),
               "nodes": [x.get("stage", x.get("error", "unknown")) for x in results]}
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    if summary["built"] != len(hosts):
        print(json.dumps(summary, separators=(",", ":")), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
