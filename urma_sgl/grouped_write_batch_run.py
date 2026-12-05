"""复用批处理版 urma_bench Host，单次拉起 64 进程执行多档 hidden 的 WRITE 矩阵。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys
import time

import paramiko

import grouped_write_batch_build as build_mod
import grouped_write_sweep as sweep
from deploy import connect, password, remote_run


PIN = build_mod.PIN
JOB = build_mod.JOB
STAGE = Path.cwd() / "urma-64clos-batch-run"
DRIVER = Path(__file__).with_name("grouped_write_batch_node.py").read_text(encoding="utf-8")
SSH_ERRORS = (OSError, EOFError, paramiko.SSHException)
RESULT_LIMIT = 65536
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
export TILEXR_WRITE_FP8_SCALE="$9"
out="$job/batch-$(echo "$hiddens" | tr ',' '_')-$(date +%H%M%S)"
mkdir -p "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
export PYTHONPATH="$job/source/tools/urma_coalesce_bench"
cd "$out"
python3 -c "$driver" --build "$job/build/urma_sgl" --output "$out" --node-index "$index" \
    --comm-ip "$bootstrap" --port "$port" --hiddens "$hiddens" --timeout "$batch_timeout" \
    --clock-lead-ms "$lead_ms" --two-port-qps "${10}" --six-port-qps "${11}"
'''


def check_build(client, digest):
    script = 'test -x "$1/build/urma_sgl/urma_bench" && test -s "$1/build/urma_sgl/urma_coalesce_kernel.o" && test "$(cat "$1/archive-sha256.txt")" = "$2"'
    rc, _, _ = remote_run(client, ["bash", "-c", script, "check", JOB, digest], 15)
    return {"exit": rc}


def run_node(client, index, hiddens_csv, bootstrap, port, batch_timeout, lead_ms, write_fp8_scale,
             two_port_qps=16, six_port_qps=48):
    try:
        rc, out, err = remote_run(
            client,
            ["timeout", "--kill-after=10", str(batch_timeout + 30), "flock", "-n",
             JOB + "/matrix.lock", "bash", "-c", REMOTE, "write-batch", JOB,
             hiddens_csv, str(index), bootstrap, str(port), str(batch_timeout), str(lead_ms), DRIVER,
             "1" if write_fp8_scale else "0", str(two_port_qps), str(six_port_qps)],
            batch_timeout + 50, output_limit=RESULT_LIMIT + 1,
        )
    except SSH_ERRORS as error:
        return {"error": type(error).__name__}
    (STAGE / f"batch-node{index}.log").write_bytes(out + b"\n" + err)
    if rc:
        return {"error": rc}
    if len(out) > RESULT_LIMIT:
        return {"error": "result_too_large"}
    try:
        return json.loads(out)
    except ValueError:
        return {"error": "result_invalid_json"}


def ensure_connection(client, host, secret):
    transport = client.get_transport()
    if transport is not None and transport.is_authenticated():
        return None
    client.close()
    try:
        connect(client, host, secret)
        client.get_transport().set_keepalive(20)
    except SSH_ERRORS as error:
        client.close()
        return type(error).__name__
    return None


def probe_node(client, digest):
    try:
        if check_build(client, digest)["exit"] != 0:
            return {"error": "build_unavailable"}
        return sweep.runner.occupancy(client, "")
    except SSH_ERRORS as error:
        client.close()
        return {"error": type(error).__name__}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    return run_batch(args)


def run_batch(args):
    global STAGE
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    hiddens = [int(h) for h in args.get("hiddens", [5120])]
    if hiddens != [5120]:
        STAGE = STAGE.with_name(STAGE.name + "-" + "-".join(map(str, hiddens)))
    attempt = int(args.get("attempt", 1))
    if attempt > 1:
        STAGE = STAGE.with_name(STAGE.name + f"-attempt{attempt}")
    lead_ms = int(args.get("clock_lead_ms", 30))
    batch_timeout = int(args.get("batch_timeout", 600))
    port = int(args.get("port", 53000))
    write_fp8_scale = args.get("write_fp8_scale", False)
    if not isinstance(write_fp8_scale, bool):
        raise ValueError("write_fp8_scale 必须为布尔值")
    six_port_qps = int(args.get("six_port_qps", 48))
    two_port_qps = int(args.get("two_port_qps", 16))
    if (six_port_qps, two_port_qps) not in ((48, 16), (48, 0), (16, 0)):
        raise ValueError("六端口与双端口 QP 数必须为 48:16、48:0 或 16:0")
    deadline = time.monotonic() + int(args.get("budget_seconds", 172800))
    assert len(hosts) == len(set(hosts)) == 8
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner = sweep.runner
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    assert (build_mod.STAGE / "source/.git/tilexr-pinned").read_text().strip() == PIN
    digest = runner.checksum(build_mod.STAGE / "source.tar.gz")
    secret = password()
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=8) as pool:
        clients = [stack.enter_context(paramiko.SSHClient()) for _ in hosts]
        last_status = None
        while time.monotonic() + batch_timeout + 60 < deadline:
            connection_errors = [ensure_connection(client, host, secret) for client, host in zip(clients, hosts)]
            probes = [pool.submit(probe_node, client, digest) if error is None else None
                      for client, error in zip(clients, connection_errors)]
            occupancy = [probe.result() if probe else {"error": error}
                         for probe, error in zip(probes, connection_errors)]
            errors = {i: row["error"] for i, row in enumerate(occupancy) if "error" in row}
            if "build_unavailable" in errors.values():
                print(json.dumps({"status": "build_unavailable", "nodes": errors}), file=sys.stderr)
                return 1
            idle = [row.get("busy") == [] and row.get("unknown") == [] for row in occupancy]
            if all(idle):
                break
            if (idle, errors) != last_status:
                runner.event(stage="waiting_idle", hiddens=hiddens, idle=idle, node_errors=errors)
                last_status = (idle, errors)
            time.sleep(5)
        else:
            print(json.dumps({"status": "no_idle_window", "last_status": last_status}), file=sys.stderr)
            return 1
        runner.event(stage="running_batch", hiddens=hiddens, idle=idle, planned=len(hiddens) * len(sweep.CASES))
        hiddens_csv = ",".join(str(h) for h in hiddens)
        t0 = time.monotonic()
        jobs = [pool.submit(run_node, client, index, hiddens_csv,
                            hosts[0], port, batch_timeout, lead_ms, write_fp8_scale, two_port_qps, six_port_qps)
                for index, client in enumerate(clients)]
        nodes = [job.result() for job in jobs]
    elapsed = round(time.monotonic() - t0, 2)
    merged = {}
    passed = 0
    failed = 0
    for h in hiddens:
        hk = str(h)
        merged[hk] = {}
        node0_rows = nodes[0].get("rows", {}).get(hk, {})
        for case in sorted(sweep.CASES):
            val = node0_rows.get(case)
            ok = isinstance(val, dict) and all(n.get("rows", {}).get(hk, {}).get(case) is True for n in nodes[1:])
            merged[hk][case] = val if ok else None
            passed += int(ok)
            failed += int(not ok)
    all_batch_ok = all(node.get("batch_ok") is True for node in nodes)
    summary = {"status": "finished" if failed == 0 and all_batch_ok else "partial",
               "elapsed_s": elapsed, "hiddens": hiddens, "passed": passed, "failed": failed,
               "planned": len(hiddens) * len(sweep.CASES), "batch_ok": all_batch_ok,
               "write_dtype": "fp8_scale" if write_fp8_scale else "bf16",
               "six_port_qps": six_port_qps,
               "two_port_qps": two_port_qps,
               "node_errors": {i: node["error"] for i, node in enumerate(nodes) if "error" in node}}
    (STAGE / "results.json").write_text(json.dumps({"summary": summary, "results": merged}, indent=2), encoding="utf-8")
    runner.event(stage="finished_batch", **summary)
    print(json.dumps(summary, separators=(",", ":")),
          file=sys.stdout if summary["status"] == "finished" else sys.stderr, flush=True)
    return 0 if summary["status"] == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
