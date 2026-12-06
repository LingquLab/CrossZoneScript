"""监测 8 台 A5 服务器全卡空闲后，并行执行 64P stage 节拍与合批 doorbell 全量测试。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys
import time

import selected_matrix as runner
import stage_merge_build as build_mod
from deploy import password, remote_run


PIN = build_mod.PIN
JOB = build_mod.JOB
STAGE = Path.cwd() / "urma-stage-merge-run-eb1b5c1"

REMOTE = r'''
set -eo pipefail
job=$1
run_id=$2
index=$3
bootstrap=$4
port=$5
batch_timeout=$6
hidden=$7
direction=$8
bs_csv=$9
packs_csv=${10}
pauses_csv=${11}
waits_csv=${12}
jetties_csv=${13}
modes_csv=${14}
dtypes_csv=${15}

out="$job/$run_id"
mkdir -p "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export LD_LIBRARY_PATH="$job/install/lib:$job/install/lib64:${LD_LIBRARY_PATH:-}"
export ASCEND_PROCESS_LOG_PATH="$out"
export PYTHONPATH="$job/source/tools/urma_coalesce_bench"
cd "$out"

IFS=',' read -r -a bs_arr <<< "$bs_csv"
IFS=',' read -r -a pack_arr <<< "$packs_csv"
IFS=',' read -r -a pause_arr <<< "$pauses_csv"
IFS=',' read -r -a wait_arr <<< "$waits_csv"
IFS=',' read -r -a jetty_arr <<< "$jetties_csv"
IFS=',' read -r -a mode_arr <<< "$modes_csv"
IFS=',' read -r -a dtype_arr <<< "$dtypes_csv"

python3 "$job/source/tools/urma_coalesce_bench/run_stage_merge.py" \
    --build "$job/build/urma_sgl" \
    --output "$out" \
    --node-index "$index" \
    --comm-ip "$bootstrap" \
    --port "$port" \
    --timeout "$batch_timeout" \
    --hidden "$hidden" \
    --direction "$direction" \
    --bs-list "${bs_arr[@]}" \
    --packs "${pack_arr[@]}" \
    --pause-us "${pause_arr[@]}" \
    --wait-stages "${wait_arr[@]}" \
    --modes "${mode_arr[@]}" \
    --dtypes "${dtype_arr[@]}" \
    --jetties "${jetty_arr[@]}"
'''


def check_build(client):
    script = (
        'test -x "$1/build/urma_sgl/urma_bench" '
        '&& test -s "$1/build/urma_sgl/urma_coalesce_kernel.o" '
        '&& test -s "$1/source/tools/urma_coalesce_bench/run_stage_merge.py"'
    )
    rc, _, _ = remote_run(client, ["bash", "-c", script, "check", JOB], 15)
    return {"exit": rc}


def run_node(client, index, run_id, bootstrap, port, batch_timeout, cfg):
    total_timeout = batch_timeout * len(cfg["jetties"]) + 60
    rc, out, err = remote_run(
        client,
        [
            "timeout", "--kill-after=10", str(total_timeout),
            "flock", "-n", JOB + "/matrix.lock",
            "bash", "-c", REMOTE, "stage-merge",
            JOB, run_id, str(index), bootstrap, str(port), str(batch_timeout),
            str(cfg["hidden"]), cfg["direction"],
            ",".join(str(x) for x in cfg["bs_list"]),
            ",".join(str(x) for x in cfg["packs"]),
            ",".join(str(x) for x in cfg["pause_us"]),
            ",".join(str(x) for x in cfg["wait_stages"]),
            ",".join(cfg["jetties"]),
            ",".join(cfg["modes"]),
            ",".join(cfg["dtypes"]),
        ],
        total_timeout + 30,
    )
    (STAGE / f"{run_id}-node{index}.log").write_bytes(out + b"\n" + err)
    lines = [line.strip() for line in out.decode(errors="replace").splitlines() if line.strip()]
    parsed = []
    for line in lines:
        try:
            parsed.append(json.loads(line))
        except json.JSONDecodeError:
            parsed.append({"raw": line})
    result = {"node": index, "exit": rc, "jetties": parsed}
    if index == 0 and rc == 0:
        remote_dir = f"{JOB}/{run_id}"
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            for fname in ("stage_merge_cases.csv", "stage_merge_report.md"):
                try:
                    sftp.get(f"{remote_dir}/{fname}", str(STAGE / f"{run_id}-{fname}"))
                except OSError as exc:
                    result[f"fetch_{fname}_error"] = type(exc).__name__
    return result


def wait_all_idle(pool, hosts, secret, deadline, min_run_reserve, poll_interval=10):
    t0 = time.monotonic()
    last_state = None
    polls = 0
    while True:
        polls += 1
        nodes = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
        idle = [row.get("busy") == [] and row.get("unknown") == [] for row in nodes]
        if all(idle):
            runner.event(stage="all_idle", polls=polls, wait_s=round(time.monotonic() - t0, 2))
            return True, round(time.monotonic() - t0, 2), nodes
        if idle != last_state:
            runner.event(stage="waiting_idle", polls=polls, idle=idle, nodes=nodes)
            last_state = idle
        if time.monotonic() + min_run_reserve >= deadline:
            runner.event(stage="idle_timeout", polls=polls, idle=idle, nodes=nodes)
            return False, round(time.monotonic() - t0, 2), nodes
        time.sleep(poll_interval)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert len(hosts) == len(set(hosts)) == 8
    budget_seconds = int(args.get("budget_seconds", 1800))
    batch_timeout = int(args.get("batch_timeout", 600))
    port = int(args.get("port", 53100))
    min_run_reserve = int(args.get("min_run_reserve", 180))
    cfg = {
        "hidden": int(args.get("hidden", 5120)),
        "direction": str(args.get("direction", "write")),
        "bs_list": [int(x) for x in args.get("bs_list", [32, 64, 128, 256, 512, 1024])],
        "packs": [int(x) for x in args.get("packs", [1])],
        "pause_us": [int(x) for x in args.get("pause_us", [10, 13, 15])],
        "wait_stages": [int(x) for x in args.get("wait_stages", [0])],
        "modes": [str(x) for x in args.get("modes", ["flat64p", "group32p", "group32p_nodrain"])],
        "dtypes": [str(x) for x in args.get("dtypes", ["bf16", "fp8_scale"])],
        "jetties": [str(x) for x in args.get("jetties", ["48_16", "24_24", "16_16", "16_8", "8_8"])],
    }

    deadline = time.monotonic() + budget_seconds
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    secret = password()

    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = list(pool.map(lambda host: runner.execute(host, secret, check_build), hosts))
        for _ in range(3):
            retry_ids = [i for i, c in enumerate(checks) if c.get("exit") != 0 and "error" in c]
            if not retry_ids:
                break
            time.sleep(3)
            for i in retry_ids:
                checks[i] = runner.execute(hosts[i], secret, check_build)
        failures = [i for i, c in enumerate(checks) if c.get("exit") != 0]
        if failures:
            print(json.dumps({"status": "build_unavailable", "nodes": failures, "checks": checks}, separators=(",", ":")), file=sys.stderr)
            return 1

        is_idle, wait_s, last_nodes = wait_all_idle(pool, hosts, secret, deadline, min_run_reserve)
        if not is_idle:
            busy_summary = {
                "status": "busy_timeout",
                "wait_idle_s": wait_s,
                "busy_nodes": [i for i, row in enumerate(last_nodes) if row.get("busy") != [] or row.get("unknown") != []],
                "nodes": last_nodes,
            }
            print(json.dumps(busy_summary, separators=(",", ":")), file=sys.stderr)
            return 2

        run_id = f"run-{int(time.time())}"
        runner.event(stage="launch", run_id=run_id, cfg=cfg)
        t0 = time.monotonic()
        jobs = [
            pool.submit(runner.execute, host, secret, run_node, index, run_id, hosts[0], port, batch_timeout, cfg)
            for index, host in enumerate(hosts)
        ]
        results = [job.result() for job in jobs]
        elapsed_s = round(time.monotonic() - t0, 2)

    all_ok = all(
        row.get("exit") == 0
        and len(row.get("jetties", [])) == len(cfg["jetties"])
        and all(j.get("passed") is True for j in row["jetties"])
        for row in results
    )
    csv_path = STAGE / f"{run_id}-stage_merge_cases.csv"
    md_path = STAGE / f"{run_id}-stage_merge_report.md"

    summary = {
        "status": "finished" if all_ok else "failed",
        "pin": PIN,
        "job": JOB,
        "run_id": run_id,
        "wait_idle_s": wait_s,
        "elapsed_s": elapsed_s,
        "cfg": cfg,
        "node_exits": [row.get("exit", row.get("error")) for row in results],
        "csv_saved": csv_path.is_file(),
        "report_saved": md_path.is_file(),
    }
    if all_ok and csv_path.is_file():
        csv_text = csv_path.read_text(encoding="utf-8")
        candidate = {**summary, "csv": csv_text}
        if len(json.dumps(candidate, separators=(",", ":")).encode("utf-8")) <= 60000:
            summary = candidate
    elif not all_ok:
        summary["nodes"] = results

    (STAGE / f"{run_id}-summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    out_stream = sys.stdout if all_ok else sys.stderr
    print(json.dumps(summary, separators=(",", ":")), file=out_stream, flush=True)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
