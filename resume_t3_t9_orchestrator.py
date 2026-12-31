#!/usr/bin/env python3
"""
T3 (remaining 80 cases) + T4-T9 (196 cases) = 276 cases msprof orchestrator on job 359c3b01 (8 nodes = 64p).
Uses clock_34ce94e_noprof_fix (TILEXR_ENABLE_PROFILING=OFF, T3 single-case HostBarrier fix).
Every 20 cases: flush checkpoint to NFS, release 20s, then poll every 5s for idle or train.py (kill train.py).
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
INSTALL_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix")
BINARY = INSTALL_DIR / "bin" / "tilexr_combine_ht_test"
LIB_DIR = INSTALL_DIR / "lib64"
MSPROF = "/usr/local/Ascend/cann-9.2.2/bin/msprof"
RUN_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261231_t3_t9_359c")
PREV_B70A_RESULTS = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261230_t1_fuseso_t3_b70a/results.jsonl")
ROUTES_SRC = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8")

JOB_PREFIX = "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"

KERNELS = {
    "local-pipeline": "tilexr_ep_combine_ht_local_pipeline_test",
    "inter-send": "tilexr_ep_combine_ht_inter_send_kernel",
    "pipeline": "tilexr_ep_combine_ht_pipeline_kernel",
    "final": "tilexr_ep_combine_ht_final_reduce_kernel",
}

WARMUP = 5
ROUNDS = 20
ITERATIONS = WARMUP + ROUNDS
BATCH_CHECKPOINT_SIZE = 20
RELEASE_SECONDS = 20
POLL_SECONDS = 5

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


def resolve_workers() -> list[tuple[str, str]]:
    workers = []
    for i in range(8):
        name = f"worker-{i}"
        dns = f"{JOB_PREFIX}-{name}.{JOB_PREFIX}"
        ip = socket.gethostbyname(dns)
        workers.append((name, ip))
    return workers


def ssh_run(ip: str, cmd: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10",
            "-o", "LogLevel=ERROR", "-p", "2222", ip, cmd,
        ],
        capture_output=True, text=True, timeout=timeout,
    )


NPU_CHECK_SCRIPT = (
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
    "    if len(sp)==2 and sp[0] in pids: info[sp[0]]=sp[1][:180]\n"
    "print(json.dumps(info))\n"
)


def check_worker_npus(item: tuple[str, str]) -> tuple[str, str, dict]:
    name, ip = item
    try:
        if name == "worker-0":
            r = subprocess.run([sys.executable, "-c", NPU_CHECK_SCRIPT], capture_output=True, text=True, timeout=20)
        else:
            r = ssh_run(ip, f"python3 -c {shlex.quote(NPU_CHECK_SCRIPT)}", timeout=25)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
        data = json.loads(lines[-1]) if lines else {"_err": f"rc={r.returncode}"}
    except Exception as e:
        data = {"_err": str(e)}
    return name, ip, data


def wait_for_ready(target_workers: list[tuple[str, str]]) -> bool:
    while not STOP_REQUESTED:
        with ThreadPoolExecutor(max_workers=len(target_workers)) as ex:
            results = list(ex.map(check_worker_npus, target_workers))

        other_busy = []
        train_pids_by_node: list[tuple[str, str, list[str]]] = []
        err_nodes = []

        for name, ip, info in results:
            if "_err" in info:
                err_nodes.append(f"{name}:{info['_err']}")
                continue
            tpids = []
            for pid, cmd in info.items():
                if "train.py" in cmd:
                    tpids.append(pid)
                else:
                    other_busy.append(f"{name}:{pid}:{cmd[:60]}")
            if tpids:
                train_pids_by_node.append((name, ip, tpids))

        if not err_nodes and not other_busy:
            if train_pids_by_node:
                total_t = sum(len(x[2]) for x in train_pids_by_node)
                log(f"Only train.py found on {len(target_workers)} node(s) ({total_t} pids); killing train.py...")
                def kill_node(item):
                    name, ip, pids = item
                    if name == "worker-0":
                        subprocess.run(["kill", "-9", *pids], capture_output=True)
                    else:
                        ssh_run(ip, f"kill -9 {' '.join(pids)} 2>/dev/null || true", timeout=15)
                with ThreadPoolExecutor(max_workers=len(train_pids_by_node)) as ex:
                    list(ex.map(kill_node, train_pids_by_node))
                time.sleep(3)
                with ThreadPoolExecutor(max_workers=len(target_workers)) as ex:
                    recheck = list(ex.map(check_worker_npus, target_workers))
                still = [f"{n}:{p}" for n, _, inf in recheck for p in inf if p != "_err"]
                if not still:
                    log(f"All {len(target_workers)*8} NPUs idle after killing train.py.")
                    return True
                log(f"Still busy after kill: {still[:6]}; re-polling in {POLL_SECONDS}s")
            else:
                log(f"All {len(target_workers)*8} NPUs are completely idle.")
                return True
        else:
            log(f"Busy/unready ({len(other_busy)} non-train, {len(err_nodes)} errs): {(other_busy[:3] + err_nodes[:2])}")
        time.sleep(POLL_SECONDS)
    return False


def build_plan() -> list[dict]:
    """Build T3 (all 240) + T4 (54) + T5 (27) + T6 (42) + T7-1 (42) + T7-2 (7) + T8 (16) + T9 (8) = 436 cases."""
    plan: list[dict] = []
    chunks5 = (256, 512, 1024, 2048, 4096)
    chunks6 = (256, 512, 1024, 2048, 4096, 8192)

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
                        "args": ["--intra-cores", str(intra), "--reducers", str(red), "--chunk", str(chunk), "--splits", str(splits), "--wait", str(wait), "--gather-fuse-so", "0"],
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

    # T6, T7-2, T8, T9 from repo perf_suite --dry-run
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
"""Executed per rank (locally on worker-0 for 8-rank or via mpirun for 64-rank)."""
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

    tmp_prof = Path(f"/tmp/tilexr/admin/msprof_359c/{case_id}/rank-{rank}")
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
    env["ASCEND_PROCESS_LOG_PATH"] = f"/tmp/tilexr/admin/plog_359c/{case_id}/rank-{rank}"
    Path(env["ASCEND_PROCESS_LOG_PATH"]).mkdir(parents=True, exist_ok=True)

    r = subprocess.run(msprof_cmd, env=env, capture_output=True, text=True, timeout=spec.get("timeout", 480))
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
        log_path.write_text(combined[-10000:], encoding="utf-8")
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
    per_round_acl = {r: [] for r in range(ROUNDS)}
    per_round_ker = {r: [] for r in range(ROUNDS)}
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

    with (case_dir / "raw_rounds.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["rank", "device", "host", "round", "iteration", "acl_us", "kernel_us", "kernel_start_us"])
        w.writeheader()
        w.writerows(rows)

    for rk in range(ranks):
        (case_dir / f"rank-{rk}.result.json").unlink(missing_ok=True)

    def stats(d):
        mx = sorted(max(d[r]) for r in range(ROUNDS))
        return {"min": mx[0], "median": statistics.median(mx), "p95": mx[18], "max": mx[-1], "mean": statistics.mean(mx)}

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


def pick_free_base_port(domain: int) -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1] - domain


def run_single_case(case: dict, routes_file: Path, hostfile: Path, worker_script: Path, w0_ip: str) -> dict:
    case_id = case["case_id"]
    case_dir = RUN_DIR / "cases" / case_id
    if case_dir.exists():
        shutil.rmtree(case_dir, ignore_errors=True)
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
        env_overrides["TILEXR_COMM_ID"] = f"{w0_ip}:29500"
        env_overrides["TILEXR_ENABLE_UDMA"] = "1"
        if six + two > 0:
            env_overrides["TILEXR_UDMA_SHARED_QP_COUNT"] = str(six + two)
            env_overrides["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(six)
    else:
        if case["mode"] != "final":
            env_overrides["TILEXR_COMM_ID"] = f"127.0.0.1:{pick_free_base_port(domain)}"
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
        "timeout": 420,
    }
    spec_path = case_dir / "spec.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")

    t0 = time.monotonic()
    if case["ranks"] == 8:
        procs = []
        try:
            for r in range(8):
                p = subprocess.Popen([sys.executable, str(worker_script), str(spec_path), str(r), str(r)])
                procs.append(p)
            rcs = [p.wait(timeout=480) for p in procs]
            if any(rc != 0 for rc in rcs):
                raise RuntimeError(f"8-rank launch failed rcs={rcs}")
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                    p.wait()
    else:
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
        for k in ("ASCEND_OPP_PATH", "ASCEND_AICPU_PATH", "ASCEND_TOOLKIT_HOME"):
            if k in os.environ:
                mpi_cmd += ["-x", k]
        mpi_cmd += [sys.executable, str(worker_script), str(spec_path)]
        r = subprocess.run(mpi_cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            (case_dir / "mpirun.log").write_text((r.stdout + "\n" + r.stderr)[-12000:], encoding="utf-8")
            raise RuntimeError(f"mpirun failed rc={r.returncode} err={r.stderr[-300:]}")

    summary = aggregate_case(case, case_dir)
    summary["elapsed_sec"] = round(time.monotonic() - t0, 2)
    (case_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def save_state(plan: list[dict], results: list[dict], failures: list[dict], status: str, next_idx: int, workers: list[tuple[str, str]]) -> None:
    state = {
        "status": status,
        "updated_at": now_cn().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "binary": str(BINARY),
        "total_planned_in_queue": len(plan),
        "completed_in_this_run": len(results),
        "failed_count": len(failures),
        "next_index": next_idx,
        "next_case_id": plan[next_idx]["case_id"] if next_idx < len(plan) else None,
        "last_completed_case_id": results[-1]["case_id"] if results else None,
        "workers": [{"name": n, "ip": ip} for n, ip in workers],
    }
    tmp = RUN_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(RUN_DIR / "state.json")


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    workers = resolve_workers()
    w0_ip = workers[0][1]
    hostfile = RUN_DIR / "hostfile_64p"
    hostfile.write_text("\n".join(f"{ip} slots=8" for _, ip in workers) + "\n", encoding="utf-8")

    # Quick MPI smoke test across all 8 Pod IPs
    mpi_chk = subprocess.run([
        "mpirun", "--allow-run-as-root", "--hostfile", str(hostfile), "-np", "8",
        "--map-by", "ppr:1:node", "--rank-by", "slot", "--bind-to", "none",
        "-mca", "plm_rsh_args", "-p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
        "-mca", "oob_tcp_if_include", "eth0", "-mca", "btl_tcp_if_include", "eth0",
        "hostname",
    ], capture_output=True, text=True, timeout=30)
    if mpi_chk.returncode != 0:
        log(f"ERROR: MPI smoke check failed rc={mpi_chk.returncode} err={mpi_chk.stderr[-400:]}")
        sys.exit(1)
    log(f"MPI 8-node smoke check PASS ({len(mpi_chk.stdout.splitlines())} hosts). w0_ip={w0_ip}")

    routes_file = RUN_DIR / "routes_ep64.u8"
    if not routes_file.is_file():
        shutil.copy2(ROUTES_SRC, routes_file)

    worker_script = RUN_DIR / "rank_worker.py"
    worker_script.write_text(RANK_WORKER_CODE, encoding="utf-8")
    worker_script.chmod(0o755)

    # Load previously completed T3 cases from b70a + any already completed in this run
    done_ids: set[str] = set()
    if PREV_B70A_RESULTS.is_file():
        for ln in PREV_B70A_RESULTS.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                o = json.loads(ln)
                if o.get("suite") == "T3":
                    done_ids.add(o["case_id"])

    results_path = RUN_DIR / "results.jsonl"
    failures_path = RUN_DIR / "failures.jsonl"
    results: list[dict] = []
    failures: list[dict] = []
    if results_path.is_file():
        for ln in results_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                o = json.loads(ln)
                results.append(o)
                done_ids.add(o["case_id"])

    full_plan = build_plan()
    plan = [c for c in full_plan if c["case_id"] not in done_ids]
    (RUN_DIR / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    log(f"Loaded {len(done_ids)} prior done T3/run cases. Remaining queue: {len(plan)} cases.")

    idx = 0
    batch_count = 0
    last_ranks = None
    save_state(plan, results, failures, "running", idx, workers)

    while idx < len(plan) and not STOP_REQUESTED:
        case = plan[idx]
        need_workers = workers if case["ranks"] == 64 else [workers[0]]
        if batch_count == 0 or (last_ranks == 8 and case["ranks"] == 64):
            save_state(plan, results, failures, "waiting_for_idle", idx, workers)
            if not wait_for_ready(need_workers):
                break
            save_state(plan, results, failures, "running", idx, workers)
        last_ranks = case["ranks"]

        log(f"Running [{idx+1}/{len(plan)}] {case['case_id']} (ranks={case['ranks']}, mode={case['mode']}, clock_align={case['clock_align']})")
        passed = False
        last_err = ""
        for attempt in (1, 2):
            try:
                summary = run_single_case(case, routes_file, hostfile, worker_script, w0_ip)
                results.append(summary)
                done_ids.add(case["case_id"])
                with results_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(summary, ensure_ascii=False) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                log(f"PASS {case['case_id']}: kernel_med={summary['kernel_us']['median']:.3f}us acl_med={summary['acl_us']['median']:.3f}us ({summary['elapsed_sec']}s)")
                passed = True
                break
            except Exception as e:
                last_err = str(e)
                if attempt == 1 and not STOP_REQUESTED:
                    log(f"RETRY {case['case_id']} after transient failure: {last_err[:160]}")
                    time.sleep(3)
        if not passed:
            fail_obj = {"case_id": case["case_id"], "suite": case["suite"], "index": idx, "error": last_err, "time": now_cn().isoformat(timespec="seconds")}
            failures.append(fail_obj)
            with failures_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fail_obj, ensure_ascii=False) + "\n")
                f.flush()
            log(f"FAIL {case['case_id']}: {last_err[:200]}")

        idx += 1
        batch_count += 1
        save_state(plan, results, failures, "running", idx, workers)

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
            save_state(plan, results, failures, "releasing_20s", idx, workers)
            batch_count = 0
            for _ in range(RELEASE_SECONDS):
                if STOP_REQUESTED:
                    break
                time.sleep(1)

    final_status = "completed_all" if idx >= len(plan) else "stopped"
    save_state(plan, results, failures, final_status, idx, workers)
    log(f"Orchestrator finished: status={final_status}, completed={len(results)}/{len(plan)}, failed={len(failures)}.")


if __name__ == "__main__":
    main()
