"""Schedule the remaining T1–T9 cases in durable batches of fifty."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import csv
import fcntl
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

from batch50 import make_batches
from checkpoint import recover
from local_run import BASE, BIN, MSPROF_RUN, OUT, REV, SRC, STATE, event, failure, nap, save
from matrix import CLUSTER, DISTRIBUTED, options
from occupancy import node_idle

SERIES = OUT/"batches-50"
TOTAL = 470


def launcher_terminated(path):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 65536))
        tail = stream.read()
    return bool(re.search(rb"\b(?:SIGTERM|SIGKILL|KILLED BY SIGNAL\s*:?\s*(?:9|15))\b", tail, re.I))


def cluster_worker_status(folder):
    launches = [*folder.glob("batch-*/launcher.log"), *folder.glob("*/performance/launcher.log")]
    if not launches:
        return {}, False
    last = max(launches, key=lambda path: path.stat().st_mtime_ns)
    codes = {path.stem: int(path.read_text()) for path in last.parent.glob("worker-*.exit")}
    signal_codes = {-9, -15, 137, 143}
    failed = set(codes.values()) - {0}
    interrupted = not (failed - signal_codes) and (bool(failed) or launcher_terminated(last))
    return codes, interrupted


def restore_cooldown(state):
    journal = OUT / "events.jsonl"
    if not journal.exists():
        return
    for line in reversed(journal.read_text().splitlines()):
        record = json.loads(line)
        if record["event"] in {"started", "batch_pass", "phase_complete"}:
            return
        if record["event"] not in {"killed", "batch_fail"}:
            continue
        # Event times are truncated to whole seconds.
        until = record["unix"] + 901
        if until <= max(time.time(), state["next_check"]):
            return
        if record["event"] == "killed" or launcher_terminated(Path(record["path"]) / "launcher.log"):
            state["next_check"] = until
            save(STATE, state)
            event("cooldown", batch=record["batch"], until=until, path=record["path"])
        return


def all_idle(nodes):
    def probe(node):
        cmd = shlex.join(["python3",str(BASE/"occupancy.py")])
        proc = subprocess.run(["ssh","-nT","-oBatchMode=yes","-oStrictHostKeyChecking=yes",
                               "-oConnectTimeout=5","root@"+node,cmd],capture_output=True,text=True,timeout=20)
        if proc.returncode or not proc.stdout.splitlines() or proc.stdout.splitlines()[-1] not in ("IDLE","BUSY"):
            raise RuntimeError("occupancy query failed for node "+node)
        return proc.stdout.splitlines()[-1]=="IDLE"
    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        return all(list(pool.map(probe,nodes)))


def acquire(suite,nodes):
    while True:
        before=time.monotonic()
        ready = all_idle(nodes) if suite in DISTRIBUTED else node_idle()
        if ready:
            return
        time.sleep(max(0,5-(time.monotonic()-before)))


def output_ok(folder, cid, n):
    summary, rounds = folder/cid/"summary.json", folder/cid/"raw_rounds.csv"
    if not summary.is_file() or not rounds.is_file():
        return False
    try:
        with rounds.open() as f:
            rows=[(int(r["rank"]),int(r["round"])) for r in csv.DictReader(f)]
        return (len(rows)==20*n and set(rows)=={(r,i) for r in range(n) for i in range(20)}
                and bool(json.loads(summary.read_text())) and json.loads((folder/"manifest.json").read_text())["clock_align"] is True)
    except (OSError,ValueError,KeyError):
        return False


def record_passes(state, batch, paths):
    for cid, path in paths.items():
        if cid not in state["passed"]:
            if MSPROF_RUN:
                state["case_paths"][cid] = str(path)
            state["passed"].append(cid)
            save(STATE,state)
            event("case_pass",case=cid,batch=batch,passed=len(state["passed"]),total=TOTAL,path=str(path),clock_align=True)


def missing_split_log(launcher, bench):
    with launcher.open("rb") as stream:
        stream.seek(max(0, launcher.stat().st_size - 8192))
        if not re.search(rb"\[Errno 2\] No such file or directory: [^\r\n]*/performance/rank-\d+/stdout\.log", stream.read()):
            return False
    groups = list(bench.glob("batch-*/launcher.log"))
    if not groups:
        return False
    latest = max(groups, key=lambda path: path.stat().st_mtime_ns)
    failure = rb"pipeline stage status|correctness=fail|mismatch|returned -\d+|\[error\]|segmentation fault|assertion failed"
    for log in (latest, *latest.parent.glob("rank-*/stdout.log")):
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 32768))
            if re.search(failure, stream.read(), re.I):
                return False
    return True


class Measured:
    def __init__(self, ids, n, batch):
        self.ids=set(ids)
        self.n=n
        self.batch=batch
        self.offsets={}
        self.seen={}

    def read(self,folder):
        paths=itertools.chain(folder.glob("batch/*.log"),folder.glob("batch-*/*.log"),
                              folder.glob("batch-*/*/stdout.log"))
        for path in paths:
            with path.open("rb") as stream:
                stream.seek(self.offsets.get(path,0))
                for raw in stream:
                    if not raw.endswith(b"\n"):
                        break
                    self.offsets[path]=stream.tell()
                    if b"correctness=pass" not in raw or b"round=24 " not in raw:
                        continue
                    fields=dict(x.split("=",1) for x in raw.decode(errors="replace").split() if "=" in x)
                    cid=fields.get("case_id")
                    if cid not in self.ids or not fields.get("rank","").isdigit():
                        continue
                    ranks=self.seen.setdefault(cid,set())
                    ranks.add(int(fields["rank"]))
                    if len(ranks)==self.n:
                        event("case_measured",case=cid,batch=self.batch,ranks=self.n)
                        self.ids.remove(cid)


def run_piece(suite, ids, attempt, number, config, state, *, pipeline=False):
    folder=attempt/"bench"
    selection=attempt/"selection.json"
    save(selection,ids)
    world=64 if suite in DISTRIBUTED else 8
    cmd=[sys.executable,str(Path(__file__).with_name("selected.py")),str(SRC),suite,str(selection),
         "--binary",str(BIN),"--routes",str(BASE/"routes.u8"),"--output",str(folder),*options(suite, MSPROF_RUN)]
    if suite in DISTRIBUTED:
        cmd += ["--mpirun",str(BASE/"mpi_rank.py"),"--hostfile",str(BASE/"mpi.hosts"),
                "--comm-id",config["nodes"][0]+":"+str(39000+number*10)]
    if suite in CLUSTER:
        cmd += ["--cycles-per-us","1000","--git-revision",REV,"--driver-version",config["driver"],"--cann-version","9.2.0"]
    env = os.environ.copy()
    if pipeline:
        env["TILEXR_MSPROF_PIPELINE"] = "1"
    clock_env = {}
    if suite in DISTRIBUTED:
        clock_env["TILEXR_CLOCK_DRIFT_WINDOW_US"] = "2000000"
        env.update(clock_env)
    save(attempt/"invocation.json",{"revision":REV,"command":cmd,"cases":ids,"clock_env":clock_env})
    monitor=Measured(ids,world,number)
    log=attempt/"launcher.log"
    event("started",batch=number,suite=suite,count=len(ids),attempt=str(attempt))
    with log.open("wb") as stream:
        worker=subprocess.Popen(cmd,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,env=env)
        try:
            while worker.poll() is None:
                monitor.read(folder)
                time.sleep(0.2 if pipeline else 2)
        finally:
            if worker.poll() is None:
                os.killpg(worker.pid,signal.SIGTERM)
                try: worker.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(worker.pid,signal.SIGKILL)
                    worker.wait()
    monitor.read(folder)
    codes={p.stem:int(p.read_text()) for p in attempt.glob("rank-*.exit")}
    by_signal,reasons=failure(folder,log)
    for ranklog in sorted(folder.glob("batch/*.log")):
        with ranklog.open("rb") as stream:
            stream.seek(max(0,ranklog.stat().st_size-1600))
            lines=stream.read().decode("utf8","replace").splitlines()
        tail=[line for line in lines[-3:] if line and len(line)<200 and "correctness=pass" not in line]
        for line in tail:
            if line not in reasons and len(reasons)<8: reasons.append(line)
    killed=by_signal or worker.returncode in (-9,137,-15,143) or any(c in (-9,137,-15,143) for c in codes.values())
    if worker.returncode and not killed:
        killed = launcher_terminated(log)
    if suite in CLUSTER and worker.returncode:
        cluster_codes, cluster_killed = cluster_worker_status(folder)
        codes.update(cluster_codes)
        if set(cluster_codes.values()) - {0, -9, -15, 137, 143}:
            killed = False
        else:
            killed = killed or cluster_killed
    paths = {cid: folder / cid for cid in ids if output_ok(folder,cid,world)}
    if MSPROF_RUN:
        from campaign_report import case_medians
        for path in paths.values():
            case_medians(path, suite, msprof=True)
    collection_error = (not MSPROF_RUN and suite in CLUSTER and worker.returncode and not killed and not any(codes.values())
                        and missing_split_log(log, folder))
    outcome = dict(exit_code=worker.returncode,rank_exits=codes,validated=list(paths),killed=killed,error=reasons)
    save(attempt/"outcome.json", outcome)
    if not MSPROF_RUN and suite in CLUSTER and worker.returncode:
        paths.update(recover(BASE, attempt.parent, suite, [cid for cid in ids if cid not in paths]))
    if not pipeline:
        record_passes(state, number, paths)
    new = list(paths)
    ok=worker.returncode==0 and len(new)==len(ids)
    outcome.update(validated=new, collection_error=bool(collection_error))
    save(attempt/"outcome.json",outcome)
    if not ok:
        kind = "killed" if killed else "collection_incomplete" if collection_error else "batch_fail"
        event(kind,batch=number,suite=suite,rc=worker.returncode,
              rank_exits=codes,validated=len(new),pending=[cid for cid in ids if cid not in new],
              error=reasons,path=str(attempt))
    if pipeline:
        return ok, killed, paths
    return ok,killed,collection_error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--retest-case")
    retest_case = parser.parse_args().retest_case
    SERIES.mkdir(parents=True,exist_ok=True)
    lock=(OUT/"scheduler.lock").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    if (BASE/"build.ok").read_text().split()!=[REV,hashlib.sha256(BIN.read_bytes()).hexdigest()]:
        raise ValueError("pinned binary digest mismatch")
    config=json.loads((BASE/"mpi.ok").read_text())
    if MSPROF_RUN:
        expected = "2c33b293411f648e944f13952fd41c4318072587558892faf0d8c3c36c34288c"
        if (BASE/"build.ok").read_text().split() != [REV, expected] or not shutil.which("msprof"):
            raise RuntimeError("expected the original EP64 binary and CANN msprof executable")
        if not STATE.exists():
            save(STATE, {"active":None,"next_check":0,"passed":[],"case_paths":{}})
    state=json.loads(STATE.read_text())
    if state["active"]:
        state.update(active=None,next_check=time.time()+900)
        save(STATE,state)
        event("interrupted",detail="interrupted run; cooldown before checking cards")
    restore_cooldown(state)
    plan_file=SERIES/"plan.json"
    if not plan_file.exists():
        plan=make_batches(SRC,[] if MSPROF_RUN else state["passed"])
        if MSPROF_RUN:
            expected_ids = {cid for group in json.loads((BASE/"results/plan.json").read_text()) for cid in group["cases"]}
            if len(expected_ids) != TOTAL or {row["id"] for group in plan for row in group} != expected_ids:
                raise ValueError("msprof case inventory differs from the original campaign")
        save(plan_file,plan)
    plan=json.loads(plan_file.read_text())
    if retest_case and not any(row["id"] == retest_case for batch in plan for row in batch):
        raise ValueError("retest case is outside the campaign plan")
    for number,rows in enumerate(plan,1):
        if all(row["id"] in state["passed"] for row in rows):
            continue
        directory=SERIES/f"batch-{number:03}"
        directory.mkdir(exist_ok=True)
        save(directory/"cases.json",rows)
        for suite,group in itertools.groupby(rows,key=lambda r:r["suite"]):
            ids=[r["id"] for r in group]
            if suite in CLUSTER and not MSPROF_RUN:
                unchecked = [cid for cid in ids if cid not in state["passed"]]
                if unchecked and any(directory.glob(suite+"-attempt-*")):
                    record_passes(state, number, recover(BASE, directory, suite, unchecked))
            isolate_first = False
            while pending := [cid for cid in ids if cid not in state["passed"]]:
                nap(state["next_check"])
                if shutil.disk_usage(BASE).free<64*1024**3:
                    raise RuntimeError("remaining space is below 64 GiB")
                event("waiting_idle",batch=number,suite=suite)
                acquire(suite,config["nodes"])
                attempt=directory/(suite+"-attempt-%03d"%(1+len(list(directory.glob(suite+"-attempt-*")))))
                attempt.mkdir()
                state["active"]=number
                save(STATE,state)
                selection = pending[:1] if isolate_first or MSPROF_RUN else pending
                if retest_case in pending:
                    selection = [retest_case]
                ok,killed,collection_error=run_piece(suite,selection,attempt,number,config,state)
                state.update(active=None,next_check=time.time()+(900 if killed else 0))
                save(STATE,state)
                if collection_error and len(selection) > 1:
                    isolate_first = not any(cid in state["passed"] for cid in selection)
                elif not ok and not killed:
                    raise RuntimeError(f"{suite} failed in batch {number}; evidence {attempt}")
                elif ok:
                    isolate_first = False
        save(directory/"complete.json",{"ids":[r["id"] for r in rows],"passed":len(state["passed"])})
        state["next_check"]=time.time()+60
        save(STATE,state)
        event("batch_pass",batch=number,passed=len(state["passed"]),total=TOTAL)
    if len(set(state["passed"]))!=TOTAL: raise RuntimeError("campaign incomplete")
    if MSPROF_RUN:
        from campaign_report import report
        result = report(BASE, msprof=True)
        save(OUT/"report.json", result)
    else:
        result = {"passed":TOTAL,"total":TOTAL,"results":str(SERIES)}
    event("phase_complete",passed=TOTAL,total=TOTAL)
    print("T7 "+json.dumps(result, separators=(",", ":")),flush=True)


if __name__=="__main__":
    try: main()
    except Exception as exc:
        message=f"{type(exc).__name__}: {str(exc)[:350]}"
        event("phase_fail",error=message)
        print("T7 "+message,flush=True)
        raise SystemExit(1)
