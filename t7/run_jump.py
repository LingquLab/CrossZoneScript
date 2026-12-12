#!/usr/bin/env python3
"""Stage and run exactly the two requested T7 profiles through the jump host."""
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import statistics
from t7_launch import CASES, ROOT, ssh, read_nodes

REV="074f32cdf932b336bfe7b3f47dc0f771d5d63f90"
BUILD=Path("/var/tmp/tilexr-t7-cann92-build-9e2917e9-"+REV[:10])
def call(node,argv,**opts):
    return subprocess.run(ssh(node,argv),check=True,timeout=opts.pop("timeout",120),**opts)

def main():
    nodes=read_nodes()
    src=ROOT/"src/tests/moonep_combine_ht"
    exe=ROOT/"runtime/bin/tilexr_combine_ht_test"
    if (ROOT/"results").exists():
        raise RuntimeError("Existing T7 results; inspect prior effects before continuing")
    with (ROOT/"bundle.py").open("rb") as f:
        p=call(nodes[0],["python3","-"],stdin=f,capture_output=True)
    expected=p.stdout.decode().splitlines()[-1].strip()
    archive=ROOT/"runtime.tar.gz"
    with archive.open("wb") as f:
        call(nodes[0],["cat",BUILD/"t7-runtime.tar.gz"],stdout=f,timeout=240)
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:
        raise RuntimeError("Leader-to-jump runtime digest mismatch")
    subprocess.run(["tar","-xzf",str(archive),"-C",str(ROOT)],check=True)
    sys.path.insert(0,str(src/"perf_suite/common"))
    from benchmark import generate_routes
    routes=ROOT/"routes.u8"
    if not routes.exists():
        generate_routes(routes,64,8192,6,256)
    if routes.stat().st_size!=64*8192*6:
        raise RuntimeError("Incorrect EP64 route size")
    route_hash=hashlib.sha256(routes.read_bytes()).hexdigest()
    import tarfile
    stage=ROOT/"inputs.tar.gz"
    with tarfile.open(stage,"w:gz",compresslevel=1) as tar:
        for name in ("t7_launch.py","runtime","src","routes.u8"):
            tar.add(ROOT/name,arcname=name)
    digest=hashlib.sha256(stage.read_bytes()).hexdigest()
    def deploy(node):
        # The idle probe always sees host-wide process occupancy, including other containers.
        call(node,["mkdir","-p",ROOT])
        with (ROOT/"t7_launch.py").open("rb") as f:
            call(node,["bash","-c",'cat > "$1"',"t7",ROOT/"t7_launch.py"],stdin=f)
        path=ROOT/f"prepare-{node}-host.log"
        with stage.open("rb") as f, path.open("wb") as log:
            result=subprocess.run(ssh(node,["bash","-c",(ROOT/"prepare_node.sh").read_text(),"t7",
                                           ROOT,digest,node]),stdin=f,stdout=log,stderr=subprocess.STDOUT,timeout=220)
        rows=[line[11:] for line in path.read_text(errors="replace").splitlines() if line.startswith("T7 runtime ")]
        if result.returncode or rows!=["/usr/local/Ascend/cann-9.2.0"]:
            raise RuntimeError(f"{node} host preflight exit {result.returncode}; see {path}")
        return node,{"location":"host","cann":rows[0]}
    with ThreadPoolExecutor(max_workers=8) as pool:
        runtimes=dict(pool.map(deploy,nodes))
    (ROOT/"runtimes.json").write_text(json.dumps(runtimes,indent=2))
    # Run the branch's real T7 entry. The node launcher replaces only rank placement and copying.
    entry=src/"perf_suite/T7_final_reduce/run.py"
    command=[sys.executable,str(entry),"--dispatch-ep","64","--full-aiv-pair","--clock-align","--no-batch",
             "--binary",str(exe),"--routes",str(routes),"--hostfile",str(ROOT/"hosts"),"--comm-id",nodes[0]+":42360",
             "--git-revision",REV,"--cann-version",",".join(sorted({r["cann"] for r in runtimes.values()})),
             "--driver-version","26.3.0.b061","--cycles-per-us","1000","--skip-idle-check",
             "--output",str(ROOT/"results"),"--timeout","54000","--mpirun",str(ROOT/"t7_launch.py"),
             "--warmup","5","--rounds","20","--verify","first-last"]
    for case in sorted(CASES): command+=["--case",case,"--profile-case",case]
    (ROOT/"launch.json").write_text(json.dumps({"command":command,"source":REV,"routes_sha256":route_hash,"archive_sha256":expected,
                                                "worker_environment":{"TILEXR_UDMA_ATTACH_EXISTING_RA":"1","TILEXR_CLOCK_TRANSPORT":"mte",
                                                                      "TILEXR_CLOCK_DRIFT_TRACK":"1","TILEXR_CLOCK_DRIFT_WINDOW_US":"10000000"}}))
    with (ROOT/"t7.log").open("wb") as log:
        p=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=55000)
    if p.returncode:
        lines=(ROOT/"t7.log").read_text(errors="replace").splitlines()
        raise RuntimeError(f"T7 entry failed {p.returncode}; {ROOT}/t7.log; "+ " ".join(lines[-2:])[:500])
    report={}
    for case in sorted(CASES):
        directory=ROOT/"results"/case
        timing=json.loads((directory/"summary.json").read_text())
        with (directory/"raw_rounds.csv").open() as f:
            rows=list(csv.DictReader(f))
        typical=directory/"profile_typical"
        if len(rows)!=64*20 or len(list(typical.glob("rank-*/*.records")))!=64:
            raise RuntimeError("Incomplete timing or profiling evidence")
        for stage_name in ("performance","profile_typical"):
            for rank in range(64):
                syncs=list((directory/stage_name/f"rank-{rank}"/"capture.clock"/f"rank{rank}").glob("clock_sync_generation*.json"))
                if not syncs or any(json.loads(x.read_text())["cycles_per_second"]!=1_000_000_000 for x in syncs):
                    raise RuntimeError(f"Clock frequency verification failed: {case} {stage_name} {rank}")
                latest=json.loads((syncs[0].parent/"clock_drift_latest.json").read_text())
                if {m["rank"] for m in latest["drift_models"] if m["state"]==2}!=set(range(64)):
                    raise RuntimeError(f"Incomplete clock fit: {case} {stage_name} {rank}")
        phases=json.loads((typical/"phase_metrics.json").read_text())
        if len(phases["ranks"])!=64 or not (typical/f"{case}.perfetto.json").stat().st_size:
            raise RuntimeError("Incomplete profiling export")
        t=timing["operator_us"]
        selection=json.loads((directory/"selected_round.json").read_text())
        ready=[r["first_final_window_ready_us"] for r in phases["ranks"] if r["first_final_window_ready_us"] is not None]
        final=[a for r in phases["ranks"] for a in r["final_aivs"]]
        report[case]={"median_us":t["median"],"p95_us":t["p95"],"output_GB_s_per_rank":8192*7168*2/(t["median"]*1000),
                      "final_io_GB_s_over_operator":timing["final_io_gbps_over_operator"],"round_rows":len(rows),
                      "selection":selection,"clock_hz":1000000000,"verify":"first-last",
                      "first_window_median_us":statistics.median(ready) if ready else None,
                      "final_compute_median_us_per_aiv":statistics.median(a["compute_us"] for a in final) if final else None,
                      "final_wait_median_us_per_aiv":statistics.median(a["wait_us"] for a in final) if final else None,
                      "profile_ranks":len(phases["ranks"]),"phase_metrics":str(typical/"phase_metrics.json")}
    evidence={"results":str(ROOT/"results"),"commit":REV,"routes_sha256":route_hash,"runtimes":runtimes,"cases":report}
    (ROOT/"bench-summary.json").write_text(json.dumps(evidence,indent=2))
    print("T7 "+json.dumps(evidence),flush=True)

if __name__=="__main__":
    main()
