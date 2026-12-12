#!/usr/bin/env python3
"""T7 cluster_bench launcher for eight SSH targets without a shared result filesystem."""
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
CASES = {"T7-2-dedicated-final24", "T7-2-reuse-all64"}
STAGES = {"performance", "profile_typical"}
ENV = r'''source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || true
export LD_LIBRARY_PATH="$1/runtime/lib:$LD_LIBRARY_PATH"
export TILEXR_CLOCK_TRANSPORT=mte
export TILEXR_CLOCK_DRIFT_TRACK=1
export TILEXR_CLOCK_DRIFT_WINDOW_US=10000000
export TILEXR_UDMA_ATTACH_EXISTING_RA=1
cd "$1" || exit 70
shift
exec "$@"'''
def prefix(node):
    modes = json.loads((ROOT/"runtimes.json").read_text())
    return ["docker","exec","-i","deepep_test"] if modes[node]["location"] == "container" else []

def ssh(node, argv):
    return ["ssh","-T","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","StrictHostKeyChecking=yes",
            "-o","UpdateHostKeys=no","root@"+str(IPv4Address(node)),shlex.join([str(v) for v in argv])]

def read_nodes():
    return [str(IPv4Address(s.split()[0])) for s in (ROOT/"hosts").read_text().splitlines()]

def check_idle(nodes):
    # One rank-free check on each of the eight hosts, with all eight devices queried concurrently.
    start=time.monotonic()
    def probe(node):
        try:
            p=subprocess.run(ssh(node,["python3",ROOT/"t7_launch.py","idle"]),capture_output=True,timeout=16)
        except subprocess.TimeoutExpired:
            return "unknown"
        if p.returncode:
            return "unknown"
        lines=[l for l in p.stdout.decode(errors="replace").splitlines() if l.startswith("T7_IDLE ")]
        return lines[-1][8:] if lines else "unknown"
    with ThreadPoolExecutor(max_workers=8) as pool:
        previous=None
        while time.monotonic()-start<12*3600:
            tick=time.monotonic()
            states=list(pool.map(probe,nodes))
            if states != previous:
                with (ROOT/"occupancy.jsonl").open("a") as f:
                    f.write(json.dumps({"unix":time.time(),"states":states})+"\n")
                previous=states
            if all(s=="idle" for s in states):
                return
            time.sleep(max(0,5-(time.monotonic()-tick)))
    raise TimeoutError("EP64 did not become idle within this watch window")

def idle():
    import re
    def device(i):
        try:
            p=subprocess.run(["npu-smi","info","-t","proc-mem","-i",str(i)],capture_output=True,timeout=7)
        except subprocess.TimeoutExpired:
            return "unknown"
        raw=p.stdout.decode(errors="replace")
        if p.returncode or not re.search(rf"NPU ID\s*:\s*{i}\b",raw):
            return "unknown"
        pids=[v.strip().lower() for v in re.findall(r"^[ \t]*Process id[ \t]*:([^\r\n]*)",raw,re.I|re.M)]
        if any(v.isdecimal() and int(v)>0 for v in pids):
            return "busy"
        return "idle" if all(v in ("0","n/a","none","-") for v in pids) else "unknown"
    with ThreadPoolExecutor(max_workers=8) as pool:
        states=list(pool.map(device,range(8)))
    state="unknown" if "unknown" in states else ("busy" if "busy" in states else "idle")
    print("T7_IDLE",state)

def node_workers(meta, group):
    # cluster_bench uses these four variables for rank/device placement; TileXR performs its own bootstrap.
    raw=sys.stdin.buffer.read(131073)
    config=json.loads(raw)
    if len(raw)>131072 or config["world"]!=64 or not config["clock_align"] or config["case"]["id"] not in CASES:
        raise ValueError("unexpected worker configuration")
    meta.parent.mkdir(parents=True,exist_ok=True)
    meta.write_bytes(raw)
    helper=ROOT/"src/tests/moonep_combine_ht/perf_suite/common/cluster_bench.py"
    workers=[]
    try:
        for local_rank in range(8):
            env=dict(os.environ,OMPI_COMM_WORLD_SIZE="64",OMPI_COMM_WORLD_LOCAL_SIZE="8",
                     OMPI_COMM_WORLD_RANK=str(group*8+local_rank),OMPI_COMM_WORLD_LOCAL_RANK=str(local_rank))
            workers.append(subprocess.Popen([sys.executable,str(helper),"--rank-worker",str(meta)],env=env,start_new_session=True))
        end=time.monotonic()+1100
        while time.monotonic()<end:
            codes=[p.poll() for p in workers]
            if any(c not in (None,0) for c in codes):
                raise RuntimeError("one or more T7 workers failed")
            if all(c==0 for c in codes):
                return
            time.sleep(.4)
        raise TimeoutError("T7 worker timeout")
    finally:
        import signal
        for sig in (signal.SIGTERM,signal.SIGKILL):
            for proc in workers:
                if proc.poll() is None:
                    try: os.killpg(proc.pid,sig)
                    except ProcessLookupError: pass
            if any(p.poll() is None for p in workers): time.sleep(1)

def transfer_results(node, directory, ranks):
    # Only move this stage's rank directories, through the already trusted jump host.
    send=ssh(node,[*prefix(node),"tar","-C",directory,"-czf","-",*[f"rank-{i}" for i in ranks]])
    with subprocess.Popen(send,stdout=subprocess.PIPE) as sender:
        try:
            subprocess.run(["tar","-C",str(directory),"-xzf","-"],stdin=sender.stdout,check=True,timeout=450)
        finally:
            sender.stdout.close()
        if sender.wait(timeout=15): raise RuntimeError("could not collect "+node)

def local_worker_call(item):
    node, group, meta = item
    cmd=ssh(node,[*prefix(node),"timeout","1150","bash","-c",ENV,"t7",ROOT,"python3",ROOT/"t7_launch.py","worker",meta,str(group)])
    with (meta.parent/f"node-{group}.log").open("wb") as log:
        p=subprocess.run(cmd,input=meta.read_bytes(),stdout=log,stderr=subprocess.STDOUT,timeout=1170)
    return p.returncode

def stage():
    argv=sys.argv[1:]
    if "-np" not in argv or argv[argv.index("-np")+1]!="64" or argv[-2]!="--rank-worker":
        raise ValueError("expected T7's 64-rank launcher command")
    meta=Path(argv[-1])
    if meta.name!="meta.json" or meta.parent.name not in STAGES or meta.parent.parent.name not in CASES or meta.parent.parent.parent!=ROOT/"results":
        raise ValueError("unexpected T7 stage path")
    nodes=read_nodes()
    check_idle(nodes)
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes=list(pool.map(local_worker_call,((node,i,meta) for i,node in enumerate(nodes))))
        # Collect diagnostics also on failures, without labelling an incomplete run as passing.
        if any(codes):
            raise RuntimeError(f"T7 worker exit statuses {codes}; rank logs remain on the eight hosts: {meta.parent}")
        jobs=[pool.submit(transfer_results,node,meta.parent,range(i*8,i*8+8)) for i,node in enumerate(nodes)]
        for job in jobs: job.result()

if __name__=="__main__":
    if sys.argv[1:]==["idle"]:
        idle()
    elif len(sys.argv)==4 and sys.argv[1]=="worker":
        node_workers(Path(sys.argv[2]),int(sys.argv[3]))
    else:
        stage()
