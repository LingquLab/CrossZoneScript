"""Monitor 8 A5 hosts for 2 idle nodes and run 16P urma_bench_connect functional tests."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
from pathlib import Path
import sys
import time

import paramiko

from common import (
    JOB_DIR,
    connect,
    make_source_tarball,
    password,
    probe_host,
    remote_run,
    silence_paramiko,
    upload_and_build_host,
)


RUN_CASE_SH = r'''
set -eo pipefail
umask 077
job=$1
py=$2
master_addr=$3
master_port=$4
node_rank=$5
case_name=$6
shift 6

out="$job/run-${case_name}-$(date +%H%M%S)"
mkdir -p "$out"
source "$(cat "$job/cann-path.txt")" > "$out/cann.log" 2>&1
export ASCEND_PROCESS_LOG_PATH="$out/ascend_log"
mkdir -p "$ASCEND_PROCESS_LOG_PATH"
cd "$job"

rc=0
timeout --kill-after=15 240 "$py" -m torch.distributed.run \
    --nnodes=2 --nproc_per_node=8 \
    --node_rank="$node_rank" \
    --master_addr="$master_addr" \
    --master_port="$master_port" \
    "$job/probe_connect.py" "$@" > "$out/stdout.log" 2> "$out/stderr.log" || rc=$?

"$py" - "$out/stdout.log" "$out/stderr.log" "$rc" "$node_rank" "$case_name" <<'PY'
import json, sys
from pathlib import Path

stdout_text = Path(sys.argv[1]).read_text(errors="replace")
stderr_text = Path(sys.argv[2]).read_text(errors="replace")
rc = int(sys.argv[3])
node_rank = int(sys.argv[4])
case_name = sys.argv[5]

events = []
for line in stdout_text.splitlines():
    line = line.strip()
    if line.startswith("{") and line.endswith("}"):
        try:
            obj = json.loads(line)
            if "stage" in obj:
                events.append(obj)
        except Exception:
            pass

res = {
    "case": case_name,
    "node_rank": node_rank,
    "exit": rc,
    "events": events,
}
if rc != 0:
    res["stdout_tail"] = stdout_text.strip()[-2000:]
    err_lines = stderr_text.splitlines()
    # Keep first exception lines before torchrun elastic_launch boilerplate
    cut = len(err_lines)
    for i, ln in enumerate(err_lines):
        if "ChildFailedError:" in ln or "Traceback (most recent call last):" in ln and i > 5:
            if "torch/distributed/run.py" in "\n".join(err_lines[i:i+6]):
                cut = i
                break
    useful = "\n".join(err_lines[:cut]).strip()
    res["stderr_tail"] = (useful[-2000:] if useful else stderr_text.strip()[-2000:])
print(json.dumps(res, separators=(",", ":")))
PY
exit "$rc"
'''


DEFAULT_CASES = [
    {
        "name": "inspect_16p",
        "args": ["--mode", "inspect", "--timeout", "180"],
    },
    {
        "name": "bf16_6p48_no2p_fm",
        "args": ["--six-groups", "3", "--two-groups", "0", "--fullmesh", "--dtype", "bf16", "--hidden", "5120", "--timeout", "180"],
    },
    {
        "name": "fp8_6p48_2p16_fm",
        "args": ["--six-groups", "3", "--with-two-port", "--fullmesh", "--dtype", "fp8_scale", "--hidden", "5120", "--timeout", "180"],
    },
]


def run_case_on_node(
    client: paramiko.SSHClient,
    host: str,
    py_path: str,
    master_addr: str,
    master_port: int,
    node_rank: int,
    case_name: str,
    case_args: list[str],
    log_dir: Path,
) -> dict:
    try:
        argv = [
            "flock", "-n", f"{JOB_DIR}/run.lock",
            "bash", "-c", RUN_CASE_SH, "run-case",
            JOB_DIR, py_path, master_addr, str(master_port), str(node_rank), case_name,
            *case_args,
        ]
        rc, out, err = remote_run(client, argv, 280, max_bytes=131072)
        (log_dir / f"{case_name}-node{node_rank}-{host}.log").write_bytes(out + b"\n---STDERR---\n" + err)
        lines = [ln for ln in out.decode(errors="replace").splitlines() if ln.startswith("{")]
        if lines:
            res = json.loads(lines[-1])
        else:
            res = {
                "case": case_name,
                "node_rank": node_rank,
                "exit": rc,
                "stdout_tail": out.decode(errors="replace").strip()[-800:],
                "stderr_tail": err.decode(errors="replace").strip()[-800:],
            }
        res["host"] = host
        return res
    except (OSError, paramiko.SSHException) as exc:
        return {"case": case_name, "node_rank": node_rank, "host": host, "exit": -1, "error": type(exc).__name__}


def wait_for_two_idle(hosts: list[str], secret: str, wait_timeout_s: int, poll_interval_s: int) -> tuple[list[dict], list[dict]]:
    deadline = time.monotonic() + wait_timeout_s
    last_probes: list[dict] = []
    while True:
        with ThreadPoolExecutor(max_workers=min(len(hosts), 8)) as pool:
            probes = list(pool.map(lambda h: probe_host(h, secret), hosts))
        last_probes = probes
        ready = [p for p in probes if p.get("idle") and p.get("py_torch_npu") and p.get("cann") and p.get("rootinfo")]
        if len(ready) >= 2:
            return ready[:2], probes
        if time.monotonic() >= deadline:
            return [], last_probes
        time.sleep(poll_interval_s)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(h)) for h in args["hosts"]]
    wait_timeout_s = int(args.get("wait_timeout_s", 300))
    poll_interval_s = int(args.get("poll_interval_s", 15))
    base_port = int(args.get("base_port", 29650))
    cases = args.get("cases", DEFAULT_CASES)

    silence_paramiko()
    secret = password()
    stage_dir = Path.cwd() / "urma-bench-16p-test"
    stage_dir.mkdir(exist_ok=True)

    t0 = time.monotonic()
    selected, last_probes = wait_for_two_idle(hosts, secret, wait_timeout_s, poll_interval_s)
    if len(selected) < 2:
        out = {
            "status": "no_two_idle_hosts",
            "elapsed_s": round(time.monotonic() - t0, 2),
            "probes": last_probes,
        }
        print(json.dumps(out, separators=(",", ":")), file=sys.stderr)
        return 2

    selected_hosts = [p["host"] for p in selected]
    py_by_host = {p["host"]: p["py_torch_npu"] for p in selected}

    # Ensure source is uploaded & built on both selected hosts
    archive, digest = make_source_tarball(stage_dir / "source.tar.gz")
    with ThreadPoolExecutor(max_workers=2) as pool:
        builds = list(pool.map(lambda h: upload_and_build_host(h, secret, archive, digest, stage_dir), selected_hosts))
    if not all(b.get("ok") for b in builds):
        out = {
            "status": "build_failed",
            "selected_hosts": selected_hosts,
            "builds": builds,
        }
        print(json.dumps(out, separators=(",", ":")), file=sys.stderr)
        return 1

    # Run 16P cases sequentially across the 2 idle hosts, reusing persistent SSH connections
    case_results = []
    all_ok = True
    c0, c1 = paramiko.SSHClient(), paramiko.SSHClient()
    try:
        connect(c0, selected_hosts[0], secret)
        connect(c1, selected_hosts[1], secret)
        for idx, case in enumerate(cases):
            case_name = case["name"]
            case_args = list(case["args"])
            port = base_port + idx
            t_case = time.monotonic()
            with ThreadPoolExecutor(max_workers=2) as pool:
                f0 = pool.submit(
                    run_case_on_node,
                    c0, selected_hosts[0], py_by_host[selected_hosts[0]],
                    selected_hosts[0], port, 0, case_name, case_args, stage_dir,
                )
                f1 = pool.submit(
                    run_case_on_node,
                    c1, selected_hosts[1], py_by_host[selected_hosts[1]],
                    selected_hosts[0], port, 1, case_name, case_args, stage_dir,
                )
                r0, r1 = f0.result(), f1.result()
            ok = (r0.get("exit") == 0 and r1.get("exit") == 0)
            if not ok:
                all_ok = False
            case_results.append({
                "case": case_name,
                "ok": ok,
                "elapsed_s": round(time.monotonic() - t_case, 2),
                "node0": r0,
                "node1": r1,
            })
            if not ok and case_name == "inspect_16p":
                break
    finally:
        c0.close()
        c1.close()

    summary = {
        "status": "passed" if all_ok else "failed",
        "selected_hosts": selected_hosts,
        "source_sha256": digest,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "cases": case_results,
    }
    (stage_dir / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    payload = json.dumps(summary, separators=(",", ":"))
    if all_ok:
        print(payload, flush=True)
        return 0
    compact_err = {
        "status": "failed",
        "selected_hosts": selected_hosts,
        "cases": [
            {
                "case": c["case"],
                "ok": c["ok"],
                "node0_exit": c["node0"].get("exit"),
                "node1_exit": c["node1"].get("exit"),
                "node0_err": (c["node0"].get("stderr_tail") or c["node0"].get("error") or "")[-600:],
                "node1_err": (c["node1"].get("stderr_tail") or c["node1"].get("error") or "")[-600:],
            }
            for c in case_results
        ],
    }
    print(json.dumps(compact_err, separators=(",", ":"))[:2800], file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
