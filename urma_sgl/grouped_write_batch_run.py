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
fp8_scale=$8
driver=$9
tag=$([ "$fp8_scale" = "1" ] && echo "fp8scale" || echo "bf16")
out="$job/batch-${tag}-$(echo "$hiddens" | tr ',' '_')-$(date +%H%M%S)"
mkdir -p "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
export PYTHONPATH="$job/source/tools/urma_coalesce_bench"
cd "$out"
extra=()
if [ "$fp8_scale" = "1" ]; then
    extra+=(--write-fp8-scale)
fi
python3 -c "$driver" --build "$job/build/urma_sgl" --output "$out" --node-index "$index" \
    --comm-ip "$bootstrap" --port "$port" --hiddens "$hiddens" --timeout "$batch_timeout" \
    --clock-lead-ms "$lead_ms" "${extra[@]}"
'''


def check_build(client):
    script = 'test -x "$1/build/urma_sgl/urma_bench" && test -s "$1/build/urma_sgl/urma_coalesce_kernel.o"'
    rc, _, _ = remote_run(client, ["bash", "-c", script, "check", JOB], 15)
    return {"exit": rc}


def run_node(client, index, hiddens_csv, bootstrap, port, batch_timeout, lead_ms, fp8_scale):
    rc, out, err = remote_run(
        client,
        ["timeout", "--kill-after=10", str(batch_timeout + 30), "flock", "-n",
         JOB + "/matrix.lock", "bash", "-c", REMOTE, "write-batch", JOB,
         hiddens_csv, str(index), bootstrap, str(port), str(batch_timeout), str(lead_ms),
         "1" if fp8_scale else "0", DRIVER],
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
    fp8_scale = bool(args.get("write_fp8_scale", False))
    assert len(hosts) == len(set(hosts)) == 8
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner = sweep.runner
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = list(pool.map(lambda host: runner.execute(host, secret, check_build), hosts))
        failures = [i for i, c in enumerate(checks) if c.get("exit") != 0]
        if failures:
            print(json.dumps({"status": "build_unavailable", "nodes": failures}), file=sys.stderr)
            return 1
        hiddens_csv = ",".join(str(h) for h in hiddens)
        t0 = time.monotonic()
        jobs = [pool.submit(runner.execute, host, secret, run_node, index, hiddens_csv,
                            hosts[0], port, batch_timeout, lead_ms, fp8_scale)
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
               "elapsed_s": elapsed, "hiddens": hiddens, "passed": passed, "failed": failed,
               "planned": len(hiddens) * len(sweep.CASES)}
    (STAGE / "results.json").write_text(json.dumps({"summary": summary, "results": merged}, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return 0 if summary["status"] == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
