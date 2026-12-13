"""Run local eight-card groups with persistent native batches and a durable event journal."""
from concurrent.futures import ThreadPoolExecutor
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

from matrix import entry, make_plan, options

BASE = Path.cwd()
SRC = BASE / "src"
OUT = BASE / "results"
BIN = BASE / "build/src/moonep/combine_ht/tilexr_combine_ht_test"
REV = "5f0838f27f9248387eb35609b5b751f1f8706abb"
JOURNAL = OUT / "events.jsonl"
STATE = OUT / "scheduler.json"
LOCAL = {"T1","T2","T3","T7a"}


def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as stream:
        json.dump(obj, stream)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def event(kind, **facts):
    with JOURNAL.open("a") as stream:
        stream.write(json.dumps(dict(event=kind, unix=int(time.time()), **facts)) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def device(index):
    result = subprocess.run(["npu-smi","info","-t","proc-mem","-i",str(index)],
                            capture_output=True, text=True, timeout=9)
    if result.returncode or not re.search(rf"NPU ID\s*:\s*{index}\b", result.stdout):
        raise ValueError("unrecognized occupancy response for device " + str(index))
    values = re.findall(r"^\s*Process id[ \t]*:([^\r\n]*)", result.stdout, re.I | re.M)
    for value in values:
        token = value.strip().lower()
        if token.isdecimal() and int(token) > 0:
            return True
        if token not in ("0","none","-","n/a") and not token.isdecimal():
            raise ValueError("unrecognized process field")
    return False


def wait_idle():
    with ThreadPoolExecutor(max_workers=8) as pool:
        while True:
            tick = time.monotonic()
            if not any(list(pool.map(device, range(8)))):
                return
            time.sleep(max(0, 5-(time.monotonic()-tick)))


def nap(until):
    time.sleep(max(0, until-time.time()))


def check_output(folder, cid):
    summary = folder / cid / "summary.json"
    rounds = folder / cid / "raw_rounds.csv"
    if not summary.is_file() or not rounds.is_file():
        return False
    try:
        with rounds.open() as stream:
            samples = {(int(r["rank"]), int(r["round"])) for r in csv.DictReader(stream)}
        return (bool(json.loads(summary.read_text()))
                and samples == {(r,i) for r in range(8) for i in range(20)}
                and json.loads((folder / "manifest.json").read_text())["clock_align"] is True)
    except (KeyError, OSError, ValueError):
        return False


def failure(folder, log):
    killed = False
    messages = []
    candidates = [log, *sorted(folder.glob("batch/*.log")), *sorted(folder.glob("*/server-*/*.log"))]
    for file in candidates[:40]:
        if not file.is_file():
            continue
        with file.open("rb") as stream:
            stream.seek(max(0, file.stat().st_size-5000))
            lines = stream.read().decode("utf8","replace").splitlines()
        for line in lines:
            if re.search(r'\bKilled\b|SIGKILL|signal 9\b|(?:exit|status|code)[^\n]{0,12}\b137\b', line, re.I):
                killed = True
            if re.search(r'failed|error|exception|runtimeerror|timeout|killed|returned non-zero|mismatch|not found', line, re.I):
                if len(messages)<4 and len(line)<600 and line not in messages:
                    messages.append(line[:170])
    return killed, messages


def run_phase(suites):
    lock = (OUT / "scheduler.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    digest = hashlib.sha256(BIN.read_bytes()).hexdigest()
    if (BASE/"build.ok").read_text().split() != [REV, digest]:
        raise RuntimeError("pinned build digest mismatch")
    plan = make_plan(SRC)
    save(OUT/"plan.json", plan)
    total = sum(len(g["cases"]) for g in plan)
    sys.path.insert(0, str(SRC/"tests/moonep_combine_ht/perf_suite/common"))
    from benchmark import generate_routes
    routes = BASE / "routes.u8"
    if not routes.exists():
        tmp = BASE/"routes.tmp"
        generate_routes(tmp,64,8192,6,256)
        tmp.replace(routes)
    if routes.stat().st_size != 64*8192*6:
        raise ValueError("unexpected route size")
    state = json.loads(STATE.read_text()) if STATE.exists() else {"next_check":0,"active":None,"passed":[]}
    passed = set(state["passed"])
    if state["active"]:
        event("interrupted", batch=state["active"], detail="supervisor restarted; waiting 900 seconds")
        state.update(next_check=time.time()+900, active=None)
        save(STATE,state)
    for group in plan:
        if group["suite"] not in suites or all(c in passed for c in group["cases"]):
            continue
        if group["suite"] not in LOCAL:
            raise ValueError("unsupported local suite")
        while True:
            nap(state["next_check"])
            if shutil.disk_usage(BASE).free < 64*1024**3:
                raise RuntimeError("shared data volume has under 64 GiB available")
            event("waiting_idle",batch=group["number"],suite=group["suite"])
            wait_idle()
            parent = OUT / ("batch-%03d-%s" % (group["number"],group["suite"]))
            parent.mkdir(exist_ok=True)
            attempt = parent / ("attempt-%03d" % (1+len(list(parent.glob("attempt-*")))))
            attempt.mkdir()
            folder = attempt/"bench"
            log = attempt/"launcher.log"
            state.update(active=group["number"])
            save(STATE,state)
            cmd = [sys.executable,str(entry(SRC,group["suite"])),"--output",str(folder),"--binary",str(BIN),
                   "--routes",str(routes),*options(group["suite"]),*group["selectors"]]
            save(attempt/"invocation.json",{"commit":REV,"sha256":digest,"command":cmd,"cases":group["cases"]})
            event("started", batch=group["number"], suite=group["suite"], attempt=attempt.name)
            def collect():
                for cid in group["cases"]:
                    if cid not in passed and check_output(folder,cid):
                        passed.add(cid)
                        state["passed"] = sorted(passed)
                        save(STATE,state)
                        event("case_pass", case=cid, batch=group["number"], passed=len(passed), total=total,
                              path=str(folder/cid), clock_align=True)
            with log.open("wb") as stream:
                proc = subprocess.Popen(cmd,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
                try:
                    while proc.poll() is None:
                        collect()
                        time.sleep(1)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid,signal.SIGTERM)
                        try: proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid,signal.SIGKILL)
                            proc.wait()
            collect()
            complete = all(c in passed for c in group["cases"])
            if proc.returncode == 0 and complete:
                state.update(active=None,next_check=time.time()+60)
                save(STATE,state)
                event("batch_pass",batch=group["number"],passed=len(passed),total=total)
                break
            by_signal, why = failure(folder,log)
            killed = by_signal or proc.returncode in (137,-9,143,-15)
            state.update(active=None,next_check=time.time()+(900 if killed else 60))
            save(STATE,state)
            event("killed" if killed else "batch_fail", batch=group["number"], rc=proc.returncode,
                  pending=[c for c in group["cases"] if c not in passed], passed=len(passed),
                  total=total, evidence=str(attempt), error=why, next_check=state["next_check"])
            if not killed:
                raise RuntimeError(f"batch {group['number']} failed; inspect {attempt}")
    event("phase_complete", suites=sorted(suites), passed=len(passed), total=total)
    print("T7 "+json.dumps({"suites":sorted(suites),"passed":len(passed),"total":total}),flush=True)


if __name__ == "__main__":
    try:
        run_phase(set(sys.argv[1:]))
    except Exception as exc:
        message = f"{type(exc).__name__}: {str(exc)[:360]}"
        event("phase_fail", error=message)
        print("T7 "+message,flush=True)
        raise SystemExit(1)
