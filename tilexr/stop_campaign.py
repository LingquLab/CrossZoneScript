"""Stop the bound campaign on its leader and verify its workers on each host."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
import sys
import time


def matches(base, exe, argv, cwd, scheduler):
    program = Path(exe).name
    python = program.startswith("python")
    if scheduler:
        return python and cwd == base and argv[1:] in (
            ["-u", "campaign.py"], ["campaign.py"], ["-u", str(base/"campaign.py")])
    binary = str(base/"build/src/moonep/combine_ht/tilexr_combine_ht_test")
    common = base/"src/tests/moonep_combine_ht/perf_suite/common"
    scripts = {str(base/"selected.py"), str(base/"mpi_rank.py"),
               str(common/"inter_benchmark.py"), str(common/"cluster_bench.py")}
    if exe == binary or argv[:1] == [binary]:
        return True
    if python and any(arg in scripts for arg in argv[1:]):
        return True
    return program in {"mpirun","mpiexec","mpiexec.hydra","timeout"} and (
        binary in argv or str(base/"mpi_rank.py") in argv)


def stop_local(base, scheduler):
    def identify(proc):
        try:
            exe = os.readlink(proc/"exe")
            argv = [os.fsdecode(t) for t in (proc/"cmdline").read_bytes().split(b"\0") if t]
            cwd = Path(os.readlink(proc/"cwd"))
            if matches(base, exe, argv, cwd, scheduler):
                return (proc/"stat").read_text().rsplit(")",1)[1].split()[19]
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
        return None

    deadline = time.monotonic()+20
    signalled = set()
    empty = 0
    while time.monotonic() < deadline:
        live = []
        for proc in Path("/proc").glob("[0-9]*"):
            token = identify(proc)
            if token is not None:
                live.append((proc,token))
        empty = 0 if live else empty+1
        if empty >= 2:
            if scheduler:
                import fcntl
                with (base/"results/scheduler.lock").open("r+") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            return {"signalled":len(signalled), "remaining":0}
        for proc,token in live:
            key = (int(proc.name),token)
            if key in signalled or identify(proc) != token:
                continue
            try:
                os.kill(key[0],signal.SIGTERM)
                signalled.add(key)
            except ProcessLookupError:
                pass
        time.sleep(0.5)
    raise RuntimeError("campaign processes are still exiting")


def main():
    from build import HERE, REV, SESSION
    from connection import connect, execute

    saved = Path("runs/tilexr-ep64-t1-t9-batch50/1/execution/args.json")
    binding = json.loads(saved.read_text(encoding="utf-8"))
    info = json.loads((SESSION/"build.json").read_text())
    if info["revision"] != REV:
        raise ValueError("run revision mismatch")
    base = info["base"]
    nodes = binding["nodes"]
    with connect(binding) as jump:
        def run(node, script, mode):
            rows = execute(jump,node,["python3","-B","-",mode,base],data=script,timeout=45)
            if len(rows) != 1: raise RuntimeError("missing campaign stop receipt")
            return json.loads(rows[0])
        script = Path(__file__).read_bytes()
        scheduler = run(nodes[0],script,"--stop-scheduler")
        with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
            workers = list(pool.map(lambda node: run(node,script,"--stop-workers"), nodes))
        status = run(nodes[0],(HERE/"scheduler_status.py").read_bytes(),"--inspect")
        if status["lock_owners"]: raise RuntimeError("scheduler lock is still held")
    print(json.dumps({"scheduler":scheduler,"lock_free":True,"worker_hosts_checked":len(workers),
                      "workers_signalled":sum(r["signalled"] for r in workers),
                      "workers_remaining":sum(r["remaining"] for r in workers),
                      "checked_total":status["checked_total"],"next_unverified":status["next_unverified"],
                      "journal_lines":status["journal_lines"]}))


if __name__ == "__main__":
    if sys.argv[1:2] in (["--stop-scheduler"], ["--stop-workers"]):
        print("T7 " + json.dumps(stop_local(Path(sys.argv[2]).resolve(),sys.argv[1]=="--stop-scheduler")))
    else:
        main()
