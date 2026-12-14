"""Inspect the existing msprof campaign after a lost SSH receipt."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import sys
import time


def processes(base, root):
    found = Counter()
    prefix = os.fsencode(str(root)) + b"/"
    binary = os.fsencode(base / "build/src/moonep/combine_ht/tilexr_combine_ht_test")
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            argv = (proc / "cmdline").read_bytes().split(b"\0")
            if not argv[0]:
                continue
            kind = Path(os.fsdecode(argv[0])).name
            if kind.startswith("python") and any(os.fsencode(root / "controller" / name) in argv
                                                 for name in ("campaign.py","msprof_pipeline.py")):
                found["scheduler"] += 1
            elif os.fsencode(root / "controller/batch_devices.py") in argv and b"--hold" in argv:
                found["reservation"] += 1
            elif argv[0] == binary:
                found["benchmark"] += 1
            elif any(prefix in arg for arg in argv) and any(
                    word in arg for arg in argv for word in (b"msprof", b"selected.py", b"mpi_rank.py")):
                found["related"] += 1
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return dict(found)


def reservation_log(path):
    if not path.is_file():
        return {"present": False}
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(max(0,size-32768))
        tail = stream.read().decode("utf-8","replace")
    labels = ("Permission denied", "Connection timed out", "Connection reset", "Broken pipe",
              "Host key verification failed", "No such file or directory", "out of memory",
              "resource temporarily unavailable", "device is busy", "Traceback", "Segmentation fault",
              "SIGTERM", "SIGKILL", "undefined symbol", "cannot open shared object file")
    codes = re.findall(r"\b(acl[A-Za-z0-9_]+) returned (-?\d+)\b",tail)
    return {"present":True,"bytes":size,"mtime_unix":int(path.stat().st_mtime),
            "acl_return_codes":codes[-6:],"diagnostics":[s for s in labels if s.lower() in tail.lower()]}


def snapshot(base, leader):
    import fcntl
    root = base / "results/msprof-01"
    result = {"processes": processes(base, root)}
    if not leader:
        return result
    state_path = root / "scheduler.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    lock_path = root / "scheduler.lock"
    locked = False
    if lock_path.exists():
        with lock_path.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                locked = True
    event_path = root / "events.jsonl"
    events = []
    if event_path.exists():
        with event_path.open("rb") as stream:
            events = [json.loads(line) for line in stream if line.endswith(b"\n")]
    started = next((row for row in reversed(events) if row["event"] == "started"), {})
    pipeline = next((row for row in reversed(events) if row["event"] == "pipeline_started"), {})
    if pipeline:
        result["batch_size"] = pipeline["batch_size"]
        result["verified_at_switch"] = pipeline["verified"]
        result["devices_acquired"] = sum(row["event"] == "batch_acquired" for row in events)
        result["devices_released"] = sum(row["event"] == "devices_released" for row in events)
        keys = ("event","unix","suite","batch","count","devices","interrupted","validating","rc","passed")
        history = [row for row in events if row["unix"] >= pipeline["unix"]]
        result["pipeline_events"] = [{k:r[k] for k in keys if k in r} for r in history[-18:]]
        result["reservation_signalled"] = any(row.get("detail") == "device reservation signalled" for row in history)
        plan = json.loads((root / "batches-20/plan.json").read_text())
        acquired = next((row for row in reversed(history) if row["event"] == "batch_acquired"), None)
        if acquired:
            batch_ids = [r["id"] for r in plan[acquired["batch"]-1]]
            pending = [cid for cid in batch_ids if cid not in state.get("passed", ())]
            result.update(planned_in_batch=len(batch_ids), pending_in_batch=len(pending), next_pending=pending[:1])
        waiting = next((row for row in reversed(history) if row["event"] == "waiting_idle"), None)
        if waiting:
            directory = root / "batches-20" / f"batch-{waiting['batch']:03}"
            result["reservation_log"] = reservation_log(directory / "device-reservation.log")
    timings = []
    wait = start = None
    for row in events:
        if row["event"] == "pipeline_started":
            break
        if row["event"] == "waiting_idle":
            wait = row["unix"]
        elif row["event"] == "started":
            start = row["unix"]
        elif row["event"] == "case_pass" and start is not None and wait is not None:
            path = Path(row["path"])
            if path.is_relative_to(root) and path.name == row["case"]:
                exports = [csv.stat().st_mtime for pat in ("op_summary*.csv","kernel_details*.csv")
                           for csv in path.rglob(pat)]
                timings.append({"case":row["case"],"wait_idle_s":start-wait,
                                "start_to_pass_s":row["unix"]-start,
                                "last_csv_to_pass_s":round(row["unix"]-max(exports),1) if exports else None})
            start = wait = None
    if timings:
        result["serial_case_timings"] = timings[-6:]
    result.update(verified=len(set(state.get("passed", []))), ledger_exists=bool(state),
                  lock_held=locked, active_batch=state.get("active"),
                  installed_files=len(list((root / "controller").glob("*.py"))),
                  cursor=len(events), cooldown_seconds=max(0, round(state.get("next_check", 0)-time.time())),
                  recent=[{k: e[k] for k in ("event","suite","batch","case","passed","rc") if k in e}
                          for e in events[-6:]], report_exists=(root / "report.json").is_file())
    if started:
        attempt = Path(started["attempt"]).resolve(strict=True)
        if not attempt.is_relative_to(root.resolve()):
            raise ValueError("unexpected attempt directory")
        selection = json.loads((attempt / "selection.json").read_text())
        result["attempt"] = attempt.name
        result["selection"] = selection[:1]
        result["outcome_exists"] = (attempt / "outcome.json").is_file()
        result["device_complete"] = (attempt / "device-complete").is_file()
        if result["outcome_exists"]:
            outcome = json.loads((attempt / "outcome.json").read_text())
            result["outcome"] = {key:outcome[key] for key in ("exit_code","validated","killed") if key in outcome}
        result["msprof_csv_count"] = sum(1 for pat in ("op_summary*.csv", "kernel_details*.csv")
                                          for _ in (attempt / "bench").rglob(pat))
    return result


def main():
    from build import REV, SESSION
    from connection import connect, execute
    binding = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    endpoint = json.loads(binding.read_text(encoding="utf-8"))
    info = json.loads((SESSION / "build.json").read_text())
    if info["revision"] != REV:
        raise ValueError("unexpected build")
    script = Path(__file__).read_bytes()
    with connect(endpoint) as jump:
        def probe(item):
            index, node = item
            mode = "leader" if index == 0 else "worker"
            try:
                rows = execute(jump, node, ["python3", "-B", "-", "--probe", info["base"], mode],
                               data=script, timeout=60)
                if len(rows) != 1:
                    raise ValueError("missing status")
                return {"node_index": index, "reachable": True, **json.loads(rows[0])}
            except RuntimeError as error:
                return {"node_index": index, "reachable": False, "diagnostic": str(error).partition(" exit ")[2][:140]}
            except (OSError, ValueError, EOFError) as error:
                return {"node_index": index, "reachable": False, "diagnostic": type(error).__name__}
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(probe, enumerate(endpoint["nodes"])))
    print(json.dumps({"nodes":statuses}, separators=(",",":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        print("T7 " + json.dumps(snapshot(Path(sys.argv[2]), sys.argv[3] == "leader")))
    else:
        main()
