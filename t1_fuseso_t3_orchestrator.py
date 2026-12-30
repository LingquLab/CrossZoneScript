#!/usr/bin/env python3
"""
T1 (Data+SO, --gather-fuse-so 1, 20 cases) + T3 (local-pipeline, 240 cases) msprof orchestrator.
Runs locally on worker-0 of ModelArts job b70ab04f (8 NPUs).
Every 20 cases: flush checkpoint to NFS and release devices for 20s, then poll every 5s for idle or train.py.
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
from pathlib import Path

CN_TZ = dt.timezone(dt.timedelta(hours=8))

INSTALL_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof_fix")
BINARY = INSTALL_DIR / "bin" / "tilexr_combine_ht_test"
LIB_DIR = INSTALL_DIR / "lib64"
MSPROF = "/usr/local/Ascend/cann-9.2.2/bin/msprof"
RUN_DIR = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261230_t1_fuseso_t3_b70a")
ROUTES_SRC = Path("/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261225_t1_t9_clock_34ce94e_msprof/routes_ep64.u8")

KERNELS = {
    "send": "tilexr_ep_combine_ht_intra_kernel",
    "local-pipeline": "tilexr_ep_combine_ht_local_pipeline_test",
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


def check_local_npus() -> dict[str, str]:
    pids: set[str] = set()
    for d in range(8):
        r = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(d)], capture_output=True, text=True, timeout=10)
        for p in re.findall(r"Process id\s*:\s*(\d+)", r.stdout):
            pids.add(p)
    info: dict[str, str] = {}
    if pids:
        ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=10).stdout
        for ln in ps.splitlines()[1:]:
            sp = ln.strip().split(None, 1)
            if len(sp) == 2 and sp[0] in pids:
                info[sp[0]] = sp[1][:200]
    return info


def wait_for_idle_or_train() -> bool:
    while not STOP_REQUESTED:
        info = check_local_npus()
        if not info:
            log("All 8 local NPUs are idle.")
            return True
        train_pids = [pid for pid, cmd in info.items() if "train.py" in cmd]
        other = [(pid, cmd[:60]) for pid, cmd in info.items() if "train.py" not in cmd]
        if not other and train_pids:
            log(f"Only train.py on NPUs ({len(train_pids)} pids); killing train.py...")
            subprocess.run(["kill", "-9", *train_pids], capture_output=True)
            time.sleep(3)
            if not check_local_npus():
                log("All 8 local NPUs idle after killing train.py.")
                return True
        else:
            log(f"NPUs busy ({len(other)} non-train pids): {other[:3]}")
        time.sleep(POLL_SECONDS)
    return False


def build_plan() -> list[dict]:
    plan: list[dict] = []
    chunks5 = (256, 512, 1024, 2048, 4096)

    # T1 Data+SO: 20 cases (--gather-fuse-so 1)
    for cores in (1, 2, 4, 8):
        for chunk in chunks5:
            plan.append({
                "suite": "T1-fuse-so",
                "case_id": f"T1-intra{cores}-chunk{chunk}",
                "mode": "send",
                "gather_fuse_so": 1,
                "args": ["--intra-cores", str(cores), "--reduce-begin", "0", "--chunk", str(chunk), "--splits", "1", "--wait", "0", "--gather-fuse-so", "1"],
                "meta": {"intra_cores": cores, "chunk": chunk, "gather_fuse_so": 1},
            })

    # T3: 240 cases (local-pipeline)
    for intra in (2, 4, 8):
        for red in (8, 16, 24, 32):
            for splits, wait in ((1, 0), (1, 1), (2, 0), (4, 0)):
                for chunk in chunks5:
                    plan.append({
                        "suite": "T3",
                        "case_id": f"T3-intra{intra}-red{red}-s{splits}-w{wait}-chunk{chunk}",
                        "mode": "local-pipeline",
                        "gather_fuse_so": 0,
                        "args": ["--intra-cores", str(intra), "--reducers", str(red), "--chunk", str(chunk), "--splits", str(splits), "--wait", str(wait), "--gather-fuse-so", "0"],
                        "meta": {"intra_cores": intra, "reducers": red, "splits": splits, "wait": wait, "chunk": chunk, "gather_fuse_so": 0},
                    })
    return plan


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
            raise ValueError(f"rank={rank} correctness != pass: {line[:180]}")
        rnd = int(fields["round"])
        elapsed = float(fields.get("latency_us", fields.get("acl_us", "nan")))
        if not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError(f"invalid acl_us on rank {rank} round {rnd}")
        result[rnd] = elapsed
    if sorted(result) != list(range(iterations)):
        raise ValueError(f"expected {iterations} rounds on rank {rank}, got {len(result)}")
    return result


def pick_free_base_port(domain: int) -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1] - domain


def run_single_case(case: dict, routes_file: Path) -> dict:
    case_id = case["case_id"]
    mode = case["mode"]
    domain = 209
    case_dir = RUN_DIR / "cases" / case_id
    if case_dir.exists():
        shutil.rmtree(case_dir, ignore_errors=True)
    case_dir.mkdir(parents=True, exist_ok=True)

    tmp_root = Path(f"/tmp/tilexr/admin/b70a_run/{case_id}")
    if tmp_root.exists():
        shutil.rmtree(tmp_root, ignore_errors=True)
    tmp_root.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = f"{LIB_DIR}:/usr/local/Ascend/cann-9.2.2/lib64:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:{env.get('LD_LIBRARY_PATH', '')}"
    env["PATH"] = f"/usr/local/Ascend/cann-9.2.2/bin:/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:{env.get('PATH', '')}"
    env["ASCEND_HOME_PATH"] = "/usr/local/Ascend/cann-9.2.2"
    env["TILEXR_COMM_ID"] = f"127.0.0.1:{pick_free_base_port(domain)}"
    env["TILEXR_ENABLE_UDMA"] = "1"
    env["ASCEND_SLOG_PRINT_TO_STDOUT"] = "0"
    env["ASCEND_GLOBAL_LOG_LEVEL"] = "3"

    t0 = time.monotonic()
    procs = []
    try:
        for rk in range(8):
            prof_dir = tmp_root / f"msprof_r{rk}"
            plog_dir = tmp_root / f"plog_r{rk}"
            prof_dir.mkdir(parents=True, exist_ok=True)
            plog_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                str(BINARY), "--mode", mode, "--world", "64",
                "--rank", str(rk), "--device", str(rk), "--domain", str(domain),
                "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
                "--iterations", str(ITERATIONS), "--verify", "auto",
                "--routes", str(routes_file), "--local-comm", "1",
                *case["args"],
            ]
            ms_cmd = [MSPROF, "--application=" + shlex.join(cmd), "--task-time=on", f"--output={prof_dir}"]
            e = dict(env)
            e["ASCEND_PROCESS_LOG_PATH"] = str(plog_dir)
            log_path = tmp_root / f"r{rk}.log"
            out_f = log_path.open("wb")
            p = subprocess.Popen(ms_cmd, env=e, stdout=out_f, stderr=subprocess.STDOUT)
            procs.append((rk, p, out_f, prof_dir, log_path))

        rcs = []
        for rk, p, out_f, _, _ in procs:
            try:
                rc = p.wait(timeout=300)
            except subprocess.TimeoutExpired:
                p.kill()
                rc = 124
            finally:
                out_f.close()
            rcs.append(rc)

        if any(rc != 0 for rc in rcs):
            for rk, _, _, _, lp in procs:
                if rcs[rk] != 0 and lp.is_file():
                    (case_dir / f"rank-{rk}.log").write_text(lp.read_text(errors="replace")[-8000:], encoding="utf-8")
            raise RuntimeError(f"non-zero rcs: {rcs}")

        per_round_acl = {r: [] for r in range(ROUNDS)}
        per_round_ker = {r: [] for r in range(ROUNDS)}
        rows = []
        host = socket.gethostname()
        for rk, _, _, prof_dir, lp in procs:
            txt = lp.read_text(errors="replace")
            acl = parse_acl(txt, rk, mode, ITERATIONS)
            tasks = native_tasks(prof_dir, ITERATIONS, KERNELS[mode])
            for it in range(WARMUP, ITERATIONS):
                rnd = it - WARMUP
                per_round_acl[rnd].append(acl[it])
                per_round_ker[rnd].append(tasks[it][1])
                rows.append({
                    "rank": rk, "device": rk, "host": host, "round": rnd, "iteration": it,
                    "acl_us": acl[it], "kernel_us": tasks[it][1], "kernel_start_us": tasks[it][0],
                })
    finally:
        for _, p, _, _, _ in procs:
            if p.poll() is None:
                p.kill()
                p.wait()
        shutil.rmtree(tmp_root, ignore_errors=True)

    with (case_dir / "raw_rounds.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["rank", "device", "host", "round", "iteration", "acl_us", "kernel_us", "kernel_start_us"])
        w.writeheader()
        w.writerows(rows)

    def stats(d):
        mx = sorted(max(d[r]) for r in range(ROUNDS))
        return {"min": mx[0], "median": statistics.median(mx), "p95": mx[18], "max": mx[-1], "mean": statistics.mean(mx)}

    summary = {
        "suite": case["suite"],
        "case_id": case_id,
        "mode": mode,
        "ranks": 8,
        "gather_fuse_so": case["gather_fuse_so"],
        "meta": case["meta"],
        "kernel_us": stats(per_round_ker),
        "acl_us": stats(per_round_acl),
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "finished_at": now_cn().isoformat(timespec="seconds"),
    }
    (case_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def save_state(plan: list[dict], results: list[dict], failures: list[dict], status: str, next_idx: int) -> None:
    state = {
        "status": status,
        "updated_at": now_cn().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "binary": str(BINARY),
        "total_planned": len(plan),
        "completed_count": len(results),
        "failed_count": len(failures),
        "next_index": next_idx,
        "next_case_id": plan[next_idx]["case_id"] if next_idx < len(plan) else None,
        "last_completed_case_id": results[-1]["case_id"] if results else None,
    }
    tmp = RUN_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(RUN_DIR / "state.json")


def main():
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    routes_file = RUN_DIR / "routes_ep64.u8"
    if not routes_file.is_file():
        shutil.copy2(ROUTES_SRC, routes_file)

    plan = build_plan()
    (RUN_DIR / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    log(f"Built T1(Data+SO)+T3 plan with {len(plan)} cases on {socket.gethostname()}.")

    results_path = RUN_DIR / "results.jsonl"
    failures_path = RUN_DIR / "failures.jsonl"
    results: list[dict] = []
    failures: list[dict] = []
    done_ids: set[str] = set()

    if results_path.is_file():
        for ln in results_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                o = json.loads(ln)
                results.append(o)
                done_ids.add(o["case_id"])
    if failures_path.is_file():
        for ln in failures_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                failures.append(json.loads(ln))

    idx = 0
    while idx < len(plan) and plan[idx]["case_id"] in done_ids:
        idx += 1

    save_state(plan, results, failures, "running", idx)
    batch_count = 0

    while idx < len(plan) and not STOP_REQUESTED:
        if batch_count == 0:
            save_state(plan, results, failures, "waiting_for_idle", idx)
            if not wait_for_idle_or_train():
                break
            save_state(plan, results, failures, "running", idx)

        case = plan[idx]
        log(f"Running [{idx+1}/{len(plan)}] {case['case_id']} (mode={case['mode']}, fuse_so={case['gather_fuse_so']})")
        try:
            summary = run_single_case(case, routes_file)
            results.append(summary)
            done_ids.add(case["case_id"])
            with results_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(summary, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            log(f"PASS {case['case_id']}: kernel_med={summary['kernel_us']['median']:.3f}us acl_med={summary['acl_us']['median']:.3f}us ({summary['elapsed_sec']}s)")
        except Exception as e:
            fail_obj = {"case_id": case["case_id"], "suite": case["suite"], "index": idx, "error": str(e), "time": now_cn().isoformat(timespec="seconds")}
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
            save_state(plan, results, failures, "releasing_20s", idx)
            batch_count = 0
            for _ in range(RELEASE_SECONDS):
                if STOP_REQUESTED:
                    break
                time.sleep(1)

    final_status = "completed_all" if idx >= len(plan) else "stopped"
    save_state(plan, results, failures, final_status, idx)
    log(f"Orchestrator finished: status={final_status}, completed={len(results)}/{len(plan)}, failed={len(failures)}.")


if __name__ == "__main__":
    main()
