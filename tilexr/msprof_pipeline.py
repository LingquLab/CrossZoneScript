"""Run twenty profiled cases per device admission, overlapping host validation."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import time


def mark_validation(src, suite, ids, options, attempt):
    from matrix import CLUSTER
    if len(ids) != 1 or "--msprof" not in options or "--profile-binary" in options or "--profile-case" in options:
        raise ValueError("expected one performance capture without a later device pass")
    common = src / "tests/moonep_combine_ht/perf_suite/common"
    sys.path.insert(0, str(common.parents[1]))
    if suite in CLUSTER:
        sys.path.insert(0, str(common))
        import cluster_bench as module
        name = "collect_performance_results"
    else:
        from perf_suite.common import benchmark as module
        name = "latency_samples"
    original = getattr(module, name)
    def after_capture(*args, **kwargs):
        # The pinned single-case entry calls this only after all rank/MPI children exit.
        # T4/T5 import latency_samples by value. Emit one marker for the whole case.
        if not after_capture.started:
            (attempt / "device-complete").touch()
            after_capture.started = True
        return original(*args, **kwargs)
    after_capture.started = False
    setattr(module, name, after_capture)


def handoff(gate, attempt):
    """A legacy selector has not launched ranks yet. Retire its exact parent at this boundary."""
    import fcntl
    from local_run import OUT, event, save
    if not attempt.resolve().is_relative_to((OUT / "batches-50").resolve()):
        return False
    parent = os.getppid()
    command = (Path("/proc") / str(parent) / "cmdline").read_bytes().split(b"\0")
    if os.fsencode(gate.with_name("campaign.py")) not in command:
        return False
    with gate.open("rb") as request:
        try:
            fcntl.flock(request, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False  # No upgrade process is waiting.
        except BlockingIOError:
            pass
        save(attempt / "handoff.json", {"parent": parent})
        event("pipeline_handoff", attempt=str(attempt))
        os.kill(parent, signal.SIGTERM)
    return True


def pending_plan(series, state, inventory):
    from local_run import save
    path = series / "plan.json"
    if not path.exists():
        passed = set(state["passed"])
        rows = [r for group in inventory for r in group if r["id"] not in passed]
        save(path, [rows[i:i+20] for i in range(0, len(rows), 20)])
    plan = json.loads(path.read_text())
    ids = [r["id"] for group in plan for r in group]
    expected = {r["id"] for group in inventory for r in group}
    if (len(expected) != 470 or len(set(ids)) != len(ids) or set(ids) | set(state["passed"]) != expected
            or any(not 1 <= len(group) <= 20 for group in plan)):
        raise ValueError("invalid twenty-case msprof plan")
    return plan


def run_batch(pool, number, rows, directory, state, config):
    from campaign import acquire, record_passes, run_piece, DISTRIBUTED
    from batch_devices import reserve
    from local_run import BASE, STATE, event, nap, save
    validators = {}
    def collect():
        for future, (cid, attempt) in list(validators.items()):
            if not future.done():
                continue
            ok, killed, paths = future.result()
            del validators[future]
            if ok:
                record_passes(state, number, paths)
            elif killed:
                return True
            else:
                raise RuntimeError(f"msprof failed for {cid}; evidence {attempt}")
        return False

    def capture(pending, agents):
        for row in pending:
            if collect():
                return True
            codes = [agent.poll() for agent in agents]
            if any(code is not None for code in codes):
                if any(code in (-9,-15,137,143) for code in codes):
                    event("killed",batch=number,suite=row["suite"],detail="device reservation signalled")
                    return True
                raise RuntimeError(f"NPU batch reservation exited during batch {number}: {codes}")
            suite, cid = row["suite"], row["id"]
            serial = 1 + len(list(directory.glob(suite + "-attempt-*")))
            attempt = directory / f"{suite}-attempt-{serial:03}"
            attempt.mkdir()
            future = pool.submit(run_piece,suite,[cid],attempt,number,config,None,pipeline=True)
            validators[future] = (cid, attempt)
            while not (attempt / "device-complete").exists() and not future.done():
                if collect():
                    return True
                time.sleep(0.05)
            if collect():
                return True
        return False

    while True:
        pending = [r for r in rows if r["id"] not in state["passed"]]
        if not pending:
            return
        nap(state["next_check"])
        if shutil.disk_usage(BASE).free < 64 * 1024**3:
            raise RuntimeError("remaining space is below 64 GiB")
        event("waiting_idle",batch=number,count=len(pending))
        scope = next((r["suite"] for r in pending if r["suite"] in DISTRIBUTED), pending[0]["suite"])
        acquire(scope, config["nodes"])
        state.update(active=number,next_check=0)
        save(STATE,state)
        with reserve(config["nodes"],scope in DISTRIBUTED,directory) as agents:
            event("batch_acquired",batch=number,count=len(pending),devices=8*len(agents))
            interrupted = capture(pending, agents)
        released = time.time()
        event("devices_released",batch=number,interrupted=interrupted,validating=len(validators))
        while validators:
            interrupted = collect() or interrupted
            if validators:
                time.sleep(0.05)
        state.update(active=None,next_check=released+(900 if interrupted else 60))
        save(STATE,state)
        if not interrupted:
            if any(r["id"] not in state["passed"] for r in rows):
                raise ValueError("batch has unverified cases")
            event("batch_pass",batch=number,passed=len(state["passed"]),total=470)
            return


def run():
    import fcntl
    from local_run import BASE, BIN, REV, STATE, OUT, event, save
    from campaign import output_ok, record_passes, DISTRIBUTED
    from campaign_report import case_medians, report
    expected = "2c33b293411f648e944f13952fd41c4318072587558892faf0d8c3c36c34288c"
    if not shutil.which("msprof") or hashlib.sha256(BIN.read_bytes()).hexdigest() != expected or (
            BASE / "build.ok").read_text().split() != [REV, expected]:
        raise RuntimeError("expected the pinned EP64 build and msprof")
    series = OUT / "batches-20"
    series.mkdir(exist_ok=True)
    gate = Path(__file__).with_name("pipeline-handoff.request")
    with gate.open("a+") as upgrade, (OUT / "scheduler.lock").open("a") as lock:
        fcntl.flock(upgrade,fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(lock,fcntl.LOCK_EX)
        state = json.loads(STATE.read_text())
        if state.get("active"):
            journal = (OUT / "events.jsonl").read_text().splitlines()
            last = json.loads(journal[-1])
            if last["event"] != "pipeline_handoff":
                state["next_check"] = max(state["next_check"], time.time()+900)
            state["active"] = None
            save(STATE,state)
        config = json.loads((BASE / "mpi.ok").read_text())
        inventory = json.loads((OUT / "batches-50/plan.json").read_text())
        plan = pending_plan(series,state,inventory)
        event("pipeline_started",batch_size=20,verified=len(state["passed"]))
        with ThreadPoolExecutor(max_workers=20) as pool:
            for number, rows in enumerate(plan, 1):
                if all(r["id"] in state["passed"] for r in rows):
                    continue
                directory = series / f"batch-{number:03}"
                directory.mkdir(exist_ok=True)
                suites = {r["id"]:r["suite"] for r in rows}
                for outcome in sorted(directory.glob("*-attempt-*/outcome.json")):
                    receipt = json.loads(outcome.read_text())
                    if receipt["exit_code"] != 0:
                        continue
                    for cid in receipt["validated"]:
                        if cid in state["passed"]:
                            continue
                        suite = suites[cid]
                        bench = outcome.parent / "bench"
                        if not output_ok(bench,cid,64 if suite in DISTRIBUTED else 8):
                            raise ValueError(f"incomplete saved output for {cid}")
                        case_medians(bench/cid,suite,msprof=True)
                        record_passes(state,number,{cid:bench/cid})
                run_batch(pool,number,rows,directory,state,config)
        result = report(BASE,msprof=True)
        save(OUT/"report.json",result)
        event("phase_complete",passed=470,total=470)
        print("T7 "+json.dumps(result,separators=(",",":")),flush=True)


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        from local_run import event
        event("phase_fail",error=str(exc)[:400])
        sys.exit("T7 "+str(exc)[:400])
