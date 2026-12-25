#!/usr/bin/env python3
"""
T1-T9 EP64 msprof benchmark orchestrator (non-profiling, clock-aligned for pipeline).
Runs on worker-0, targets the latter 32p of each 64p supernode:
  worker-4..7  (12.16.51.135, 12.16.57.27, 12.16.38.63, 12.16.39.43)
  worker-12..15 (12.16.36.35, 12.16.29.212, 12.16.25.133, 12.16.46.106)
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import re
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CN_TZ = dt.timezone(dt.timedelta(hours=8))

REPO_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e")
INSTALL_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof")
BINARY = INSTALL_DIR / "bin" / "tilexr_combine_ht_test"
LIB_DIR = INSTALL_DIR / "lib64"
MSPROF = "/usr/local/Ascend/cann-9.2.2/bin/msprof"
RUN_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof")
ROUTES_SRC = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/t9_opt4/routes_ep64.u8")

TARGET_WORKERS = [
    ("worker-4", "12.16.51.135"),
    ("worker-5", "12.16.57.27"),
    ("worker-6", "12.16.38.63"),
    ("worker-7", "12.16.39.43"),
    ("worker-12", "12.16.36.35"),
    ("worker-13", "12.16.29.212"),
    ("worker-14", "12.16.25.133"),
    ("worker-15", "12.16.46.106"),
]

KERNELS = {
    "send": "tilexr_ep_combine_ht_intra_kernel",
    "reduce": "tilexr_ep_combine_ht_intra_kernel",
    "local-pipeline": "tilexr_ep_combine_ht_local_pipeline_test",
    "inter-send": "tilexr_ep_combine_ht_inter_send_kernel",
    "pipeline": "tilexr_ep_combine_ht_pipeline_kernel",
    "final": "tilexr_ep_combine_ht_final_reduce_kernel",
}

WARMUP = 5
ROUNDS = 20
ITERATIONS = WARMUP + ROUNDS
BATCH_CHECKPOINT_SIZE = 20
RELEASE_SECONDS = 30
POLL_SECONDS = 5
DEADLINE_STR = "2026-12-25 13:55:00"
DEADLINE_DT = dt.datetime.strptime(DEADLINE_STR, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN_TZ)

STOP_REQUESTED = False


def handle_sig(signum, frame):
    global STOP_REQUESTED
    STOP_REQUESTED = True


signal.signal(signal.SIGTERM, handle_sig)
signal.signal(signal.SIGINT, handle_sig)


def now_cn() -> dt.datetime:
    return dt.datetime.now(CN_TZ)


def log(msg: str) -> None:
    print(f"[{now_cn().strftime('%H:%M:%S')}] {msg}", flush=True)


def ssh_run(ip: str, cmd: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10",
            "-o", "LogLevel=ERROR", "-p", "2222", ip, cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )


def check_worker_npus(item: tuple[str, str]) -> tuple[str, str, dict]:
    name, ip = item
    py = (
        "import json,re,subprocess\n"
        "pids=set()\n"
        "for d in range(8):\n"
        "  r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True)\n"
        "  for p in re.findall(r'Process id\\s*:\\s*(\\d+)',r.stdout): pids.add(p)\n"
        "info={}\n"
        "if pids:\n"
        "  ps=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True).stdout\n"
        "  for ln in ps.splitlines()[1:]:\n"
        "    sp=ln.strip().split(None,1)\n"
        "    if len(sp)==2 and sp[0] in pids: info[sp[0]]=sp[1][:200]\n"
        "print(json.dumps(info))\n"
    )
    try:
        r = ssh_run(ip, f"python3 -c {shlex.quote(py)}", timeout=20)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
        data = json.loads(lines[-1]) if lines else {"_err": f"rc={r.returncode}"}
    except Exception as e:
        data = {"_err": str(e)}
    return name, ip, data


def is_train_py(cmdline: str) -> bool:
    return "train.py" in cmdline


def wait_for_cluster_ready() -> bool:
    """Poll every 5s until all 8 target workers are idle or only running train.py (kill train.py)."""
    while not STOP_REQUESTED:
        if now_cn() >= DEADLINE_DT:
            log("Reached hard deadline while waiting for cluster.")
            return False

        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(check_worker_npus, TARGET_WORKERS))

        other_busy = []
        train_pids_by_ip: dict[str, list[str]] = {}
        err_nodes = []

        for name, ip, info in results:
            if "_err" in info:
                err_nodes.append(f"{name}:{info['_err']}")
                continue
            for pid, cmd in info.items():
                if is_train_py(cmd):
                    train_pids_by_ip.setdefault(ip, []).append(pid)
                else:
                    other_busy.append(f"{name}:{pid}:{cmd[:60]}")

        if not err_nodes and not other_busy:
            if train_pids_by_ip:
                log(f"Only train.py found on target 64p ({sum(len(v) for v in train_pids_by_ip.values())} pids); killing train.py...")
                def kill_ip(kv):
                    ip, pids = kv
                    ssh_run(ip, f"kill -9 {' '.join(pids)} 2>/dev/null || true", timeout=15)
                with ThreadPoolExecutor(max_workers=8) as ex:
                    list(ex.map(kill_ip, train_pids_by_ip.items()))
                time.sleep(3)
                # Re-verify idle
                with ThreadPoolExecutor(max_workers=8) as ex:
                    recheck = list(ex.map(check_worker_npus, TARGET_WORKERS))
                still_busy = [
                    f"{n}:{p}" for n, _, inf in recheck for p in inf if p != "_err"
                ]
                if not still_busy:
                    log("All 64 NPUs idle after killing train.py.")
                    return True
                log(f"Still busy after kill: {still_busy[:8]}; re-polling in {POLL_SECONDS}s")
            else:
                log("All 64 NPUs are completely idle.")
                return True
        else:
            summary = (other_busy[:3] + err_nodes[:2])
            log(f"Cluster busy/unready ({len(other_busy)} non-train pids, {len(err_nodes)} errs): {summary}")

        time.sleep(POLL_SECONDS)
    return False


def build_plan(routes_file: Path) -> list[dict]:
    """Generate the exact 470-case T1-T9 plan matching TileXR perf_suite."""
    plan: list[dict] = []
    chunks5 = (256, 512, 1024, 2048, 4096)
    chunks6 = (256, 512, 1024, 2048, 4096, 8192)

    # T1: 20 cases (8 ranks, send)
    for cores in (1, 2, 4, 8):
        for chunk in chunks5:
            plan.append({
                "suite": "T1",
                "case_id": f"T1-intra{cores}-chunk{chunk}",
                "mode": "send",
                "ranks": 8,
                "args": ["--intra-cores", str(cores), "--reduce-begin", "0", "--chunk", str(chunk), "--splits", "1", "--wait", "0"],
                "qp_counts": [0, 0],
                "clock_align": False,
                "meta": {"intra_cores": cores, "chunk": chunk},
            })

    # T2: 20 cases (8 ranks, reduce)
    for cores in (8, 16, 24, 32):
        for chunk in chunks5:
            plan.append({
                "suite": "T2",
                "case_id": f"T2-reducers{cores}-chunk{chunk}",
                "mode": "reduce",
                "ranks": 8,
                "args": ["--reducers", str(cores), "--reduce-begin", "0", "--chunk", str(chunk), "--splits", "1", "--wait", "0"],
                "qp_counts": [0, 0],
                "clock_align": False,
                "meta": {"reducers": cores, "chunk": chunk},
            })

    # T3: 240 cases (8 ranks, local-pipeline)
    for intra in (2, 4, 8):
        for red in (8, 16, 24, 32):
            for splits, wait in ((1, 0), (1, 1), (2, 0), (4, 0)):
                for chunk in chunks5:
                    plan.append({
                        "suite": "T3",
                        "case_id": f"T3-intra{intra}-red{red}-s{splits}-w{wait}-chunk{chunk}",
                        "mode": "local-pipeline",
                        "ranks": 8,
                        "args": ["--intra-cores", str(intra), "--reducers", str(red), "--chunk", str(chunk), "--splits", str(splits), "--wait", str(wait)],
                        "qp_counts": [0, 0],
                        "clock_align": False,
                        "meta": {"intra_cores": intra, "reducers": red, "splits": splits, "wait": wait, "chunk": chunk},
                    })

    # T4: 54 cases (64 ranks, inter-send)
    t4_cfgs = (
        ("A1", 8, 1, 2, 1), ("A2", 4, 2, 2, 1), ("A3", 2, 4, 2, 1), ("A4", 1, 8, 2, 1),
        ("B1", 16, 1, 1, 1), ("B2", 8, 2, 1, 1), ("B3", 4, 4, 1, 1), ("B4", 2, 8, 1, 1), ("B5", 1, 16, 1, 1),
    )
    for label, ic, ps, p0, p1 in t4_cfgs:
        tot0, tot1 = ic * ps * p0, ic * ps * p1
        for chunk in chunks6:
            plan.append({
                "suite": "T4",
                "case_id": f"T4-{label}-chunk{chunk}",
                "mode": "inter-send",
                "ranks": 64,
                "args": [
                    "--intra-cores", "8", "--reducers", "32",
                    "--inter-cores", str(ic), "--peer-slots", str(ps),
                    "--port0-jetties", str(p0), "--port1-jetties", str(p1),
                    "--batch-rounds", "1", "--chunk", str(chunk), "--splits", "1", "--wait", "0",
                ],
                "qp_counts": [tot0, tot1],
                "clock_align": False,
                "meta": {"config": label, "inter_cores": ic, "peer_slots": ps, "port0": p0, "port1": p1, "chunk": chunk},
            })

    # T5: 27 cases (64 ranks, inter-send)
    t5_cfgs = (
        ("A1", 8, 1, 1, 1), ("A2", 8, 1, 2, 1), ("A3", 8, 1, 1, 2), ("A4", 8, 1, 2, 2),
        ("B1", 8, 2, 1, 1), ("A5", 8, 1, 3, 3), ("B2", 8, 3, 1, 1),
        ("C1", 4, 2, 2, 1), ("C2", 4, 2, 2, 2),
    )
    for label, ic, ps, p0, p1 in t5_cfgs:
        tot0, tot1 = ic * ps * p0, ic * ps * p1
        for chunk in (256, 1024, 4096):
            plan.append({
                "suite": "T5",
                "case_id": f"T5-{label}-chunk{chunk}",
                "mode": "inter-send",
                "ranks": 64,
                "args": [
                    "--intra-cores", "8", "--reducers", "32",
                    "--inter-cores", str(ic), "--peer-slots", str(ps),
                    "--port0-jetties", str(p0), "--port1-jetties", str(p1),
                    "--batch-rounds", "1", "--chunk", str(chunk), "--splits", "1", "--wait", "0",
                ],
                "qp_counts": [tot0, tot1],
                "clock_align": False,
                "meta": {"config": label, "inter_cores": ic, "peer_slots": ps, "port0": p0, "port1": p1, "chunk": chunk},
            })

    # T6, T7-2, T8, T9: use perf_suite --dry-run to get exact manifests & custom_order files
    dry_root = RUN_DIR / "dry_manifests"
    dry_root.mkdir(parents=True, exist_ok=True)
    suite_dir = REPO_DIR / "tests" / "moonep_combine_ht" / "perf_suite"
    sys.path.insert(0, str(suite_dir / "common"))
    import cluster_bench as cb

    def add_cluster_suite(suite_name: str, script_rel: str, clock_align: bool):
        out_d = dry_root / suite_name
        if out_d.exists():
            shutil.rmtree(out_d)
        cmd = [sys.executable, str(suite_dir / script_rel), "--output", str(out_d), "--dry-run"]
        if clock_align:
            cmd.append("--clock-align")
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        manifest = json.loads((out_d / "manifest.json").read_text(encoding="utf-8"))
        for c in manifest["cases"]:
            preset = c.get("custom_order_preset")
            custom_file = out_d / (f"custom_order_{preset}.u8" if preset else "custom_order.u8")
            cli = cb.case_cli_args(c, c["mode"], custom_file)
            plan.append({
                "suite": suite_name,
                "case_id": c["id"],
                "mode": c["mode"],
                "ranks": 64,
                "args": cli,
                "qp_counts": c["qp_counts"],
                "clock_align": bool(clock_align and c["mode"] == "pipeline"),
                "meta": c["config"],
            })

    add_cluster_suite("T6", "T6_inter_rotation/run.py", clock_align=False)

    # T7-1: 42 cases (8 ranks, final)
    for blocks in (4, 8, 16, 24, 32, 48, 64):
        for chunk in chunks6:
            plan.append({
                "suite": "T7-1",
                "case_id": f"T7-1-blocks{blocks}-chunk{chunk}",
                "mode": "final",
                "ranks": 8,
                "args": ["--final-blocks", str(blocks), "--chunk", str(chunk), "--splits", "1", "--wait", "0"],
                "qp_counts": [0, 0],
                "clock_align": False,
                "meta": {"final_blocks": blocks, "chunk": chunk},
            })

    add_cluster_suite("T7-2", "T7_final_reduce/run.py", clock_align=True)
    add_cluster_suite("T8", "T8_chunk_pipeline/run.py", clock_align=True)
    add_cluster_suite("T9", "T9_e2e_core_budget/run.py", clock_align=True)
    return plan


RANK_WORKER_CODE = r'''#!/usr/bin/env python3
"""Executed per rank (either locally on worker-4 for 8-rank or via mpirun for 64-rank)."""
import csv, json, math, os, re, shlex, shutil, socket, subprocess, sys
from pathlib import Path

def native_tasks(directory: Path, iterations: int, kernel: str):
    paths = sorted(directory.rglob("op_summary*.csv")) + sorted(directory.rglob("kernel_details*.csv"))
    for csv_path in paths:
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = {n.lower().replace(" ", "").replace("_", ""): n for n in (reader.fieldnames or ())}
            name = fields.get("opname") or fields.get("name")
            start = fields.get("taskstarttime(us)") or fields.get("starttime(us)")
            dur = fields.get("taskduration(us)") or fields.get("duration(us)")
            if not (name and start and dur):
                continue
            rows = [(float(r[start]), float(r[dur])) for r in reader if kernel in r[name]]
        if len(rows) == iterations and all(math.isfinite(s) and math.isfinite(e) and e > 0 for s, e in rows):
            return sorted(rows)
    raise ValueError(f"expected {iterations} {kernel} tasks under {directory}, found {len(paths)} csvs")

def parse_acl(log_text: str, rank: int, mode: str, iterations: int):
    result = {}
    for line in log_text.splitlines():
        if not re.match(rf"^(?:world=\d+ )?rank={rank} ", line):
            continue
        fields = dict(f.split("=", 1) for f in line.split() if "=" in f)
        if fields.get("mode") != mode:
            continue
        if fields.get("correctness") != "pass":
            raise ValueError(f"rank={rank} correctness != pass: {line[:200]}")
        rnd = int(fields["round"])
        elapsed = float(fields.get("latency_us", fields.get("acl_us", "nan")))
        if not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError(f"invalid acl_us on rank {rank} round {rnd}")
        result[rnd] = elapsed
    if sorted(result) != list(range(iterations)):
        raise ValueError(f"expected {iterations} rounds on rank {rank}, got {len(result)}")
    return result

def main():
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if len(sys.argv) >= 3:
        rank = int(sys.argv[2])
        local_rank = int(sys.argv[3])
    else:
        rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
        local_rank = int(os.environ["OMPI_COMM_WORLD_LOCAL_RANK"])

    device = local_rank
    case_id = spec["case_id"]
    mode = spec["mode"]
    iterations = spec["iterations"]
    warmup = spec["warmup"]
    out_dir = Path(spec["case_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        spec["binary"], "--mode", mode, "--world", "64",
        "--rank", str(rank), "--device", str(device),
        "--domain", str(spec["domain"]),
        "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
        "--iterations", str(iterations), "--verify", "auto",
        "--routes", spec["routes"],
    ]
    if mode in ("send", "reduce", "local-pipeline"):
        cmd += ["--local-comm", "1"]
    cmd += spec["args"]
    if spec.get("clock_align"):
        cmd += ["--clock-align", "1"]

    tmp_prof = Path(f"/tmp/tilexr/admin/msprof/{case_id}/rank-{rank}")
    if tmp_prof.exists():
        shutil.rmtree(tmp_prof, ignore_errors=True)
    tmp_prof.mkdir(parents=True, exist_ok=True)

    msprof_cmd = [
        spec["msprof"],
        "--application=" + shlex.join(cmd),
        "--task-time=on",
        f"--output={tmp_prof}",
    ]
    env = dict(os.environ)
    env.update(spec.get("env", {}))
    env["ASCEND_SLOG_PRINT_TO_STDOUT"] = "0"
    env["ASCEND_GLOBAL_LOG_LEVEL"] = "3"
    env["ASCEND_PROCESS_LOG_PATH"] = f"/tmp/tilexr/admin/plog/{case_id}/rank-{rank}"
    Path(env["ASCEND_PROCESS_LOG_PATH"]).mkdir(parents=True, exist_ok=True)

    r = subprocess.run(msprof_cmd, env=env, capture_output=True, text=True, timeout=spec.get("timeout", 600))
    log_path = out_dir / f"rank-{rank}.log"
    combined = r.stdout + ("\n---STDERR---\n" + r.stderr if r.stderr else "")
    res_obj = {"rank": rank, "device": device, "host": socket.gethostname(), "rc": r.returncode}
    try:
        if r.returncode != 0:
            raise RuntimeError(f"msprof/bin exited {r.returncode}")
        acl = parse_acl(r.stdout, rank, mode, iterations)
        tasks = native_tasks(tmp_prof, iterations, spec["kernel"])
        rounds = []
        for it in range(warmup, iterations):
            rounds.append({
                "round": it - warmup,
                "iteration": it,
                "acl_us": acl[it],
                "kernel_us": tasks[it][1],
                "kernel_start_us": tasks[it][0],
            })
        res_obj["ok"] = True
        res_obj["rounds"] = rounds
    except Exception as e:
        res_obj["ok"] = False
        res_obj["error"] = str(e)
        log_path.write_text(combined[-12000:], encoding="utf-8")
    finally:
        shutil.rmtree(tmp_prof, ignore_errors=True)
        shutil.rmtree(env["ASCEND_PROCESS_LOG_PATH"], ignore_errors=True)

    (out_dir / f"rank-{rank}.result.json").write_text(json.dumps(res_obj), encoding="utf-8")
    return 0 if res_obj["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
'''


def aggregate_case(case: dict, case_dir: Path) -> dict:
    ranks = case["ranks"]
    per_round_acl: dict[int, list[float]] = {r: [] for r in range(ROUNDS)}
    per_round_ker: dict[int, list[float]] = {r: [] for r in range(ROUNDS)}
    rows = []
    for rk in range(ranks):
        p = case_dir / f"rank-{rk}.result.json"
        if not p.is_file():
            raise RuntimeError(f"missing {p.name}")
        d = json.loads(p.read_text(encoding="utf-8"))
        if not d.get("ok"):
            raise RuntimeError(f"rank {rk} failed: {d.get('error')}")
        for item in d["rounds"]:
            rnd = item["round"]
            per_round_acl[rnd].append(item["acl_us"])
            per_round_ker[rnd].append(item["kernel_us"])
            rows.append({
                "rank": rk, "device": d["device"], "host": d["host"],
                "round": rnd, "iteration": item["iteration"],
                "acl_us": item["acl_us"], "kernel_us": item["kernel_us"],
                "kernel_start_us": item["kernel_start_us"],
            })

    # Write raw_rounds.csv
    with (case_dir / "raw_rounds.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["rank", "device", "host", "round", "iteration", "acl_us", "kernel_us", "kernel_start_us"])
        w.writeheader()
        w.writerows(rows)

    # Remove per-rank json files to keep NFS clean
    for rk in range(ranks):
        (case_dir / f"rank-{rk}.result.json").unlink(missing_ok=True)

    def stats(per_round: dict[int, list[float]]) -> dict:
        maxes = sorted(max(per_round[r]) for r in range(ROUNDS))
        med = statistics.median(maxes)
        p95 = maxes[18] if len(maxes) >= 19 else maxes[-1]  # 19th item of 20 (0-indexed 18), matches prior report
        return {"min": maxes[0], "median": med, "p95": p95, "max": maxes[-1], "mean": statistics.mean(maxes)}

    return {
        "suite": case["suite"],
        "case_id": case["case_id"],
        "mode": case["mode"],
        "ranks": ranks,
        "clock_align": case["clock_align"],
        "meta": case["meta"],
        "kernel_us": stats(per_round_ker),
        "acl_us": stats(per_round_acl),
        "finished_at": now_cn().isoformat(timespec="seconds"),
    }


def run_single_case(case: dict, routes_file: Path, hostfile: Path, worker_script: Path) -> dict:
    case_id = case["case_id"]
    case_dir = RUN_DIR / "cases" / case_id
    if case_dir.exists():
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)

    domain = 209
    env_overrides: dict[str, str] = {
        "LD_LIBRARY_PATH": f"{LIB_DIR}:/usr/local/Ascend/cann-9.2.2/lib64:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:{os.environ.get('LD_LIBRARY_PATH', '')}",
        "PATH": f"/usr/local/Ascend/cann-9.2.2/bin:/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:{os.environ.get('PATH', '')}",
        "ASCEND_HOME_PATH": "/usr/local/Ascend/cann-9.2.2",
        "PYTHONPYCACHEPREFIX": "/tmp/tilexr/admin/pycache",
    }
    if case["ranks"] == 64:
        six, two = case["qp_counts"]
        env_overrides["TILEXR_COMM_ID"] = f"{TARGET_WORKERS[0][1]}:29500"
        env_overrides["TILEXR_ENABLE_UDMA"] = "1"
        if six + two > 0:
            env_overrides["TILEXR_UDMA_SHARED_QP_COUNT"] = str(six + two)
            env_overrides["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(six)
    else:
        if case["mode"] not in ("reduce", "final"):
            # Pick a free ephemeral port on worker-4 (base = port - domain)
            env_overrides["TILEXR_COMM_ID"] = f"127.0.0.1:{29500 + (abs(hash(case_id)) % 2000)}"
            env_overrides["TILEXR_ENABLE_UDMA"] = "1"

    spec = {
        "case_id": case_id,
        "mode": case["mode"],
        "binary": str(BINARY),
        "msprof": MSPROF,
        "routes": str(routes_file),
        "domain": domain,
        "warmup": WARMUP,
        "iterations": ITERATIONS,
        "args": case["args"],
        "clock_align": case["clock_align"],
        "kernel": KERNELS[case["mode"]],
        "case_dir": str(case_dir),
        "env": env_overrides,
        "timeout": 480,
    }
    spec_path = case_dir / "spec.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")

    t0 = time.monotonic()
    if case["ranks"] == 8:
        # Run 8 ranks in parallel on worker-4
        w4_ip = TARGET_WORKERS[0][1]
        launch_sh = (
            f"set -e; "
            f"source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
            f"pids=(); "
            f"for r in 0 1 2 3 4 5 6 7; do "
            f"  python3 {shlex.quote(str(worker_script))} {shlex.quote(str(spec_path))} $r $r & "
            f"  pids+=($!); "
            f"done; "
            f"fail=0; for p in \"${{pids[@]}}\"; do wait $p || fail=1; done; exit $fail"
        )
        r = ssh_run(w4_ip, f"bash -lc {shlex.quote(launch_sh)}", timeout=540)
        if r.returncode != 0:
            raise RuntimeError(f"8-rank launch failed rc={r.returncode} err={r.stderr[-400:]}")
    else:
        # Run 64 ranks via mpirun from worker-0
        mpi_cmd = [
            "timeout", "--kill-after=15", "540",
            "mpirun", "--allow-run-as-root",
            "--hostfile", str(hostfile),
            "-np", "64",
            "--map-by", "ppr:8:node",
            "--rank-by", "slot",
            "--bind-to", "none",
            "-mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
            "-mca", "oob_tcp_if_include", "eth0",
            "-mca", "btl_tcp_if_include", "eth0",
        ]
        for k, v in env_overrides.items():
            mpi_cmd += ["-x", f"{k}={v}"]
        mpi_cmd += [sys.executable, str(worker_script), str(spec_path)]
        r = subprocess.run(mpi_cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            (case_dir / "mpirun.log").write_text((r.stdout + "\n" + r.stderr)[-12000:], encoding="utf-8")
            raise RuntimeError(f"mpirun failed rc={r.returncode} err={r.stderr[-400:]}")

    summary = aggregate_case(case, case_dir)
    summary["elapsed_sec"] = round(time.monotonic() - t0, 2)
    (case_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def save_state(plan: list[dict], results: list[dict], failures: list[dict], status: str, next_idx: int) -> None:
    state = {
        "status": status,
        "updated_at": now_cn().isoformat(timespec="seconds"),
        "deadline": DEADLINE_DT.isoformat(timespec="seconds"),
        "commit": "34ce94ede2144010bc1032e17fe9594502992ae5",
        "binary": str(BINARY),
        "total_planned": len(plan),
        "completed_count": len(results),
        "failed_count": len(failures),
        "next_index": next_idx,
        "next_case_id": plan[next_idx]["case_id"] if next_idx < len(plan) else None,
        "last_completed_case_id": results[-1]["case_id"] if results else None,
        "workers": [w[0] for w in TARGET_WORKERS],
    }
    tmp = RUN_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(RUN_DIR / "state.json")


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    hostfile = RUN_DIR / "hostfile_64p"
    hostfile.write_text("\n".join(f"{ip} slots=8" for _, ip in TARGET_WORKERS) + "\n", encoding="utf-8")

    routes_file = RUN_DIR / "routes_ep64.u8"
    if not routes_file.is_file():
        if ROUTES_SRC.is_file():
            shutil.copy2(ROUTES_SRC, routes_file)
        else:
            sys.path.insert(0, str(REPO_DIR / "tests" / "moonep_combine_ht" / "perf_suite" / "common"))
            import benchmark as bm
            bm.generate_routes(routes_file, 64, 8192, 6, 256)

    worker_script = RUN_DIR / "rank_worker.py"
    worker_script.write_text(RANK_WORKER_CODE, encoding="utf-8")
    worker_script.chmod(0o755)

    plan = build_plan(routes_file)
    (RUN_DIR / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    log(f"Built T1-T9 plan with {len(plan)} cases. Hard deadline: {DEADLINE_DT.isoformat()}")

    results_path = RUN_DIR / "results.jsonl"
    failures_path = RUN_DIR / "failures.jsonl"
    results: list[dict] = []
    failures: list[dict] = []
    done_ids: set[str] = set()

    if results_path.is_file():
        for line in results_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                results.append(obj)
                done_ids.add(obj["case_id"])
    if failures_path.is_file():
        for line in failures_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                failures.append(json.loads(line))

    idx = 0
    while idx < len(plan) and plan[idx]["case_id"] in done_ids:
        idx += 1

    save_state(plan, results, failures, "running", idx)
    batch_count = 0

    while idx < len(plan) and not STOP_REQUESTED:
        if now_cn() >= DEADLINE_DT:
            log("Hard deadline reached. Stopping cleanly.")
            break

        if batch_count == 0:
            save_state(plan, results, failures, "waiting_for_idle", idx)
            if not wait_for_cluster_ready():
                break
            save_state(plan, results, failures, "running", idx)

        case = plan[idx]
        log(f"Running [{idx+1}/{len(plan)}] {case['case_id']} (ranks={case['ranks']}, mode={case['mode']}, clock_align={case['clock_align']})")
        try:
            summary = run_single_case(case, routes_file, hostfile, worker_script)
            results.append(summary)
            done_ids.add(case["case_id"])
            with results_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(summary, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            log(f"PASS {case['case_id']}: kernel_med={summary['kernel_us']['median']:.3f}us acl_med={summary['acl_us']['median']:.3f}us ({summary['elapsed_sec']}s)")
        except Exception as e:
            fail_obj = {
                "case_id": case["case_id"], "suite": case["suite"], "index": idx,
                "error": str(e), "time": now_cn().isoformat(timespec="seconds"),
            }
            failures.append(fail_obj)
            with failures_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fail_obj, ensure_ascii=False) + "\n")
                f.flush()
            log(f"FAIL {case['case_id']}: {e}")

        idx += 1
        batch_count += 1
        save_state(plan, results, failures, "running", idx)

        if batch_count >= BATCH_CHECKPOINT_SIZE and idx < len(plan) and not STOP_REQUESTED:
            ckpt = RUN_DIR / f"checkpoint_{len(results):04d}.json"
            ckpt.write_text(json.dumps({
                "checkpoint_at": now_cn().isoformat(timespec="seconds"),
                "completed": len(results),
                "failed": len(failures),
                "next_index": idx,
                "next_case_id": plan[idx]["case_id"],
            }, indent=2), encoding="utf-8")
            log(f"Checkpoint flushed ({len(results)} completed). Releasing devices for {RELEASE_SECONDS}s...")
            save_state(plan, results, failures, "releasing_30s", idx)
            batch_count = 0
            for _ in range(RELEASE_SECONDS):
                if STOP_REQUESTED or now_cn() >= DEADLINE_DT:
                    break
                time.sleep(1)

    final_status = "completed_all" if idx >= len(plan) else "stopped_at_deadline"
    save_state(plan, results, failures, final_status, idx)
    log(f"Orchestrator exiting with status={final_status}, completed={len(results)}/{len(plan)}, failed={len(failures)}.")


if __name__ == "__main__":
    main()
