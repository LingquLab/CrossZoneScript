"""复用已编译的双 32P 与 64P 对照程序，逐档 hidden 等待卡空闲。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from itertools import product
import json
import logging
from pathlib import Path
import sys
import time

import selected_matrix as runner
from deploy import password, remote_run


PIN = "41def665f05456909aaac59c76202e3f3e26e144"
JOB = "/var/tmp/tilexr-urma-64clos-pack-gated-68f83e1f-41def66"
STAGE = Path.cwd() / "urma-64clos-write-existing"
SOURCE_STAGE = Path.cwd() / "urma-64clos-pack-gated-41def66"
HIDDEN_SIZES = (5120, 2048, 4096)
CASES = {f"{bs}-write-{pack}-{mode}" for bs, pack, mode in
         product((64, 128, 256, 512), range(1, 5), ("group32p", "flat64p"))}
CASE_TIMEOUT = 180
GROUP_TIMEOUT = len(CASES) * CASE_TIMEOUT + 120
DRIVER = Path(__file__).with_name("grouped_write_node.py").read_text(encoding="utf-8")
REMOTE = r'''
set -eo pipefail
job=$1
hidden=$2
index=$3
bootstrap=$4
port=$5
case_timeout=$6
driver=$7
out="$job/write-hidden-$hidden"
mkdir "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
export PYTHONPATH="$job/source/tools/urma_coalesce_bench"
cd "$out"
python3 -c "$driver" --build "$job/build/urma_sgl" --output "$out" --node-index "$index" \
    --comm-ip "$bootstrap" --port "$port" --hidden "$hidden" --timeout "$case_timeout"
'''


def check_build(client, digest):
    script = 'test -x "$1/build/urma_sgl/urma_bench" && test -s "$1/build/urma_sgl/urma_coalesce_kernel.o" && test "$(cat "$1/archive-sha256.txt")" = "$2"'
    rc, _, _ = remote_run(client, ["bash", "-c", script, "check", JOB, digest], 15)
    return {"exit": rc}


def run_node(client, index, hidden, bootstrap, port):
    rc, out, err = remote_run(client, ["timeout", "--kill-after=10", str(GROUP_TIMEOUT), "flock", "-n",
                                      JOB + "/matrix.lock", "bash", "-c", REMOTE, "write-sweep", JOB,
                                      str(hidden), str(index), bootstrap, str(port), str(CASE_TIMEOUT), DRIVER],
                              GROUP_TIMEOUT + 20)
    (STAGE / f"h{hidden}-node{index}.log").write_bytes(out + b"\n" + err)
    return {"error": rc} if rc else json.loads(out)


def sweep(pool, hosts, secret, state, deadline):
    for slot, hidden in enumerate(HIDDEN_SIZES):
        key = str(hidden)
        if key in state["finished"]:
            continue
        if slot:
            runner.event(stage="pausing", hidden=hidden, seconds=10)
            time.sleep(10)
        last_idle = None
        while True:
            if time.monotonic() + GROUP_TIMEOUT + 40 >= deadline:
                return "no_idle_window"
            nodes = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
            idle = [row.get("busy") == [] and row.get("unknown") == [] for row in nodes]
            if all(idle):
                break
            if idle != last_idle:
                runner.event(stage="waiting_idle", hidden=hidden, idle=idle)
                last_idle = idle
            time.sleep(5)
        state["pending"] = hidden
        runner.save(state)
        runner.event(stage="running_hidden", hidden=hidden, idle=idle, planned=len(CASES))
        jobs = [pool.submit(runner.execute, host, secret, run_node, index, hidden, hosts[0], 50000 + 160 * slot)
                for index, host in enumerate(hosts)]
        nodes = [job.result().get("rows", {}) for job in jobs]
        if any(set(rows) != CASES for rows in nodes):
            return "hidden_evidence_incomplete"
        state["finished"][key] = {
            case: result if isinstance(result, dict) and all(rows[case] is True for rows in nodes[1:]) else None
            for case, result in nodes[0].items()
        }
        state["pending"] = None
        runner.save(state)
        runner.event(stage="finished_hidden", hidden=hidden, passed=sum(v is not None for v in state["finished"][key].values()))
    return "finished"


def main(prepare=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert len(hosts) == len(set(hosts)) == 8
    deadline = time.monotonic() + args["budget_seconds"]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    state_path = STAGE / "checkpoint.json"
    identity = {"revision": PIN, "hosts": hosts, "hidden_sizes": list(HIDDEN_SIZES)}
    state = (json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists()
             else {**identity, "finished": {}, "pending": None})
    assert all(state[key] == value for key, value in identity.items())
    if state["pending"]:
        return 1
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        if prepare:
            checks = prepare(hosts, secret)
        else:
            assert (SOURCE_STAGE / "source/.git/tilexr-pinned").read_text().strip() == PIN
            digest = runner.checksum(SOURCE_STAGE / "source.tar.gz")
            checks = [runner.execute(host, secret, check_build, digest) for host in hosts]
        runner.event(stage="reuse_build", nodes=checks)
        failures = [i for i, check in enumerate(checks) if check.get("exit") != 0]
        if failures:
            print(json.dumps({"status": "build_unavailable", "nodes": failures}), file=sys.stderr)
            return 1
        status = sweep(pool, hosts, secret, state, deadline)
    values = [v for cases in state["finished"].values() for v in cases.values()]
    summary = {"status": status, "finished_hidden": list(state["finished"]), "passed": sum(v is not None for v in values),
               "failed": sum(v is None for v in values), "planned": len(CASES) * len(HIDDEN_SIZES),
               "pending": state["pending"]}
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    if status != "finished" or summary["failed"]:
        print(json.dumps(summary, separators=(",", ":")), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
