"""复用批处理版 urma_bench Host，单次拉起 64 进程执行多档 hidden 的 WRITE 矩阵。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys
import time

import grouped_write_batch_build as build_mod
import grouped_write_sweep as sweep
from deploy import password, remote_run


PIN = build_mod.PIN
JOB = build_mod.JOB
STAGE = Path.cwd() / "urma-64clos-batch-run"
DRIVER = Path(__file__).with_name("grouped_write_batch_node.py").read_text(encoding="utf-8")
REMOTE = r'''
set -eo pipefail
job=$1
hiddens=$2
index=$3
bootstrap=$4
port=$5
batch_timeout=$6
lead_ms=$7
driver=$8
out="$job/batch-$(echo "$hiddens" | tr ',' '_')-$(date +%H%M%S)"
mkdir -p "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
export PYTHONPATH="$job/source/tools/urma_coalesce_bench"
cd "$out"
python3 -c "$driver" --build "$job/build/urma_sgl" --output "$out" --node-index "$index" \
    --comm-ip "$bootstrap" --port "$port" --hiddens "$hiddens" --timeout "$batch_timeout" \
    --clock-lead-ms "$lead_ms"
'''


def check_build(client):
    script = 'test -x "$1/build/urma_sgl/urma_bench" && test -s "$1/build/urma_sgl/urma_coalesce_kernel.o"'
    rc, _, _ = remote_run(client, ["bash", "-c", script, "check", JOB], 15)
    return {"exit": rc}


def run_node(client, index, hiddens_csv, bootstrap, port, batch_timeout, lead_ms):
    rc, out, err = remote_run(
        client,
        ["timeout", "--kill-after=10", str(batch_timeout + 30), "flock", "-n",
         JOB + "/matrix.lock", "bash", "-c", REMOTE, "write-batch", JOB,
         hiddens_csv, str(index), bootstrap, str(port), str(batch_timeout), str(lead_ms), DRIVER],
        batch_timeout + 50,
    )
    (STAGE / f"batch-node{index}.log").write_bytes(out + b"\n" + err)
    return {"error": rc} if rc else json.loads(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    hiddens = [int(h) for h in args.get("hiddens", [10240, 2048])]
    lead_ms = int(args.get("clock_lead_ms", 30))
    batch_timeout = int(args.get("batch_timeout", 600))
    port = int(args.get("port", 53000))
    wait_idle_seconds = int(args.get("wait_idle_seconds", 0))
    poll_interval_seconds = int(args.get("poll_interval_seconds", 5))
    assert len(hosts) == len(set(hosts)) == 8
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner = sweep.runner
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    secret = password()
    waited_s = 0.0
    with ThreadPoolExecutor(max_workers=8) as pool:
        def check_with_retry(host):
            res = {}
            for attempt in range(3):
                res = runner.execute(host, secret, check_build)
                if res.get("exit") == 0 or res.get("status") != "unreachable":
                    return res
                time.sleep(2)
            return res

        checks = list(pool.map(check_with_retry, hosts))
        failures = [i for i, c in enumerate(checks) if c.get("exit") != 0]
        if failures:
            print(json.dumps({"status": "build_unavailable", "nodes": failures,
                              "details": {str(i): checks[i] for i in failures}}, separators=(",", ":")),
                  file=sys.stderr)
            return 1
        if wait_idle_seconds > 0:
            wait_t0 = time.monotonic()
            wait_deadline = wait_t0 + wait_idle_seconds
            last_idle = None
            while True:
                occ = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
                idle = [row.get("busy") == [] and row.get("unknown") == [] for row in occ]
                if all(idle):
                    waited_s = round(time.monotonic() - wait_t0, 2)
                    runner.event(stage="idle_acquired", hiddens=hiddens, waited_s=waited_s, idle=idle)
                    break
                if idle != last_idle:
                    runner.event(stage="waiting_idle", hiddens=hiddens, idle=idle)
                    last_idle = idle
                if time.monotonic() >= wait_deadline:
                    waited_s = round(time.monotonic() - wait_t0, 2)
                    runner.event(stage="no_idle_window", hiddens=hiddens, waited_s=waited_s, idle=idle)
                    print(json.dumps({"status": "no_idle_window", "waited_s": waited_s, "idle": idle},
                                     separators=(",", ":")), file=sys.stderr)
                    return 1
                time.sleep(poll_interval_seconds)
        hiddens_csv = ",".join(str(h) for h in hiddens)
        runner.event(stage="running_batch", hiddens=hiddens, port=port, batch_timeout=batch_timeout)
        t0 = time.monotonic()
        jobs = [pool.submit(runner.execute, host, secret, run_node, index, hiddens_csv,
                            hosts[0], port, batch_timeout, lead_ms)
                for index, host in enumerate(hosts)]
        nodes = [job.result() for job in jobs]
    elapsed = round(time.monotonic() - t0, 2)
    merged = {}
    passed = 0
    failed = 0
    for h in hiddens:
        hk = str(h)
        merged[hk] = {}
        node0_rows = nodes[0].get("rows", {}).get(hk, {})
        for case, val in node0_rows.items():
            ok = isinstance(val, dict) and all(n.get("rows", {}).get(hk, {}).get(case) is True for n in nodes[1:])
            merged[hk][case] = val if ok else None
            passed += int(ok)
            failed += int(not ok)
    summary = {"status": "finished" if failed == 0 and passed == len(hiddens) * len(sweep.CASES) else "partial",
               "waited_s": waited_s, "elapsed_s": elapsed, "hiddens": hiddens, "passed": passed, "failed": failed,
               "planned": len(hiddens) * len(sweep.CASES)}
    runner.event(stage="finished_batch", **summary)
    (STAGE / "results.json").write_text(json.dumps({"summary": summary, "results": merged}, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return 0 if summary["status"] == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
