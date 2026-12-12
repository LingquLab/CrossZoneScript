"""Resume the verified candidate while keeping each node's launching SSH session open."""
import json
import re
import shlex
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SOURCE = "candidate-df20b3b2223e"
OUTPUT = SOURCE + "-resume1"
PHASES = ("mem_split", "ratio_bs32_128", "pure_bs256_1024")


def node(mode, index, phase=None):
    import csv
    import os
    import shutil
    import subprocess

    old = Path(SOURCE).resolve()
    dest = Path(OUTPUT).resolve()
    idx = int(index)
    sys.path.insert(0, str(old))
    import run as bench
    from run_dispatch_nightly import build_matrix

    if mode == "survey":
        subprocess.run(["sha256sum","--quiet","-c","checksums"],cwd=old,check=True)
        executable = (old/"build/urma_bench").resolve()
        for proc in Path("/proc").glob("[0-9]*"):
            try:
                if (proc/"exe").resolve(strict=True) == executable:
                    raise RuntimeError("Candidate worker is still active")
            except OSError:
                continue
        prior = old/"launcher/ratio_bs32_128"
        end = prior/"exit"
        receipt = int(end.read_text().strip())
        elapsed = round(end.stat().st_mtime-(prior/"pid").stat().st_mtime,2)
        done = {p:[c.name for c in build_matrix(p) if bench.is_case_completed(old/"results"/p,c,idx,64)]
                for p in PHASES}
        return {"prior_exit":receipt,"elapsed_s":elapsed,"exit_unix":int(end.stat().st_mtime),"done":done}
    if mode == "seed":
        done = json.load(sys.stdin)
        for name in ("run.py","run_dispatch_nightly.py","candidate.py","build"):
            (dest/name).symlink_to(old/name)
        for p, names in done.items():
            cases = {c.name:c for c in build_matrix(p)}
            folder = dest/"results"/p
            folder.mkdir(parents=True)
            for name in names:
                assert bench.is_case_completed(old/"results"/p,cases[name],idx,64)
                (folder/name).symlink_to(old/"results"/p/name,target_is_directory=True)
        return {}
    if mode == "work":
        leader, port = sys.argv[4:6]
        receipt = dest/"launcher"/phase
        receipt.mkdir(parents=True)
        trace = receipt/"term.trace"
        argv = [sys.executable,"-Bu",str(dest/"candidate.py"),"worker",OUTPUT,phase,index,port,leader]
        tracer = shutil.which("strace")
        traced = False
        if tracer:
            base = [tracer,"-tt","-e","trace=none","-e","signal=SIGTERM","-o"]
            check = subprocess.run(base+[str(receipt/"probe.trace"),"/bin/true"],capture_output=True,timeout=10)
            if check.returncode == 0:
                argv = base+[str(trace)]+argv
                traced = True
        # Session and cgroup fields belong to this launcher, saved alongside its own receipts.
        (receipt/"session.json").write_text(json.dumps({"session":os.getsid(0),"pid":os.getpid(),
            "cgroup":Path("/proc/self/cgroup").read_text(),"traced":traced,
            "has_job_id":any(os.environ.get(k) for k in ("SLURM_JOB_ID","PBS_JOBID","LSB_JOBID"))}))
        (receipt/"started").write_text(str(time.time()))
        with (receipt/"console.log").open("xb") as console:
            rc = subprocess.run(argv,stdout=console,stderr=subprocess.STDOUT).returncode
        (receipt/"exit").write_text(str(rc))
        return {"code":rc}
    if mode == "inspect":
        receipt = dest/"launcher"/phase
        log = receipt/"term.trace"
        signals = []
        if log.exists():
            for line in log.read_text(errors="replace").splitlines():
                if "--- SIGTERM" in line:
                    fields=dict(re.findall(r"\b(si_code|si_pid)=([A-Z_0-9]+)",line))
                    signals.append(fields)
        path = dest/"results"/phase
        statepath = path/f"resume_state_node{idx}.json"
        state = json.loads(statepath.read_text()) if statepath.is_file() else {}
        end = receipt/"exit"
        start = receipt/"started"
        return {"code":int(end.read_text()) if end.exists() else None,
                "elapsed_s":round(end.stat().st_mtime-float(start.read_text()),2) if end.exists() else None,
                "signals":signals[:4],"traced":log.exists(),
                "skipped":state.get("skipped_completed"),"new_pass":state.get("ran_passed"),
                "failed":state.get("ran_failed"),"cases":sum(bench.is_case_completed(path,c,idx,64) for c in build_matrix(phase))}
    if mode == "verify":
        rows = []
        for p in PHASES:
            for case in build_matrix(p):
                folder = dest/"results"/p
                assert bench.is_case_completed(folder,case,idx,64)
                if idx == 0:
                    data = json.loads((folder/case.name/"result.json").read_text())
                    rows.append([p,case.name,data["slowest_rank_us"]["p50"],data["bandwidth_gb_s_per_rank"]["total"]["p50"]])
        if idx==0:
            with (dest/"nightly-case-status.csv").open("x",newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["phase","case","slowest_rank_p50_us","total_p50_GB_s_per_rank"])
                writer.writerows(rows)
            assert len(rows)==528
        return {"verified":528}
    raise ValueError("Unknown node operation")


def controller():
    from dispatch_cluster import ROOT, node_command, read_nodes, remote, wait_idle
    from t7_launch import ssh
    import subprocess

    nodes = read_nodes()
    items = list(enumerate(nodes))
    src = Path(__file__).read_bytes()
    entry = OUTPUT+"/resume.py"
    def stage(item):
        _,n = item
        remote(n,node_command('mkdir -m 700 -- "$1" && cat > "$2"',OUTPUT,entry),input=src,capture_output=True)
    def invoke(item, mode, *args, payload=None):
        index,n = item
        cmd=node_command('exec python3 -B "$@"',entry,mode,index,*args)
        response=remote(n,cmd,input=payload,capture_output=True,timeout=120)
        return json.loads(response.stdout)
    state = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(stage,items))
        surveyed=list(pool.map(lambda item:invoke(item,"survey"),items))
        if not all(r["prior_exit"]==143 for r in surveyed):
            raise RuntimeError("A node has a different terminal state")
        common={p:sorted(set.intersection(*(set(r["done"][p]) for r in surveyed))) for p in PHASES}
        state["prior"]=[{k:v for k,v in r.items() if k!="done"} for r in surveyed]
        state["retained"]={p:len(cases) for p,cases in common.items()}
        (ROOT/(OUTPUT+"-state.json")).write_text(json.dumps(state))
        list(pool.map(lambda item:invoke(item,"seed",payload=json.dumps(common).encode()),items))
        for j,(phase,target) in enumerate(zip(PHASES,(96,378,54))):
            if len(common[phase])==target:
                continue
            wait_idle(nodes,pool,OUTPUT+"-"+phase)
            def run(item):
                index,n=item
                command=node_command('exec python3 -Bu "$@"',entry,"work",index,phase,nodes[0],str(42110+j*200))
                cli=ssh(n,command)
                cli[1:1]=["-o","ServerAliveInterval=15","-o","ServerAliveCountMax=4"]
                result=subprocess.run(cli,capture_output=True,timeout=28800)
                row=invoke(item,"inspect",phase)
                row["ssh_exit"]=result.returncode
                return row
            rows=list(pool.map(run,items))
            state[phase]=rows
            (ROOT/(OUTPUT+"-state.json")).write_text(json.dumps(state))
            if not all(r["code"]==0 and r["cases"]==target and r["failed"]==0 and r["skipped"]==len(common[phase]) for r in rows):
                print(json.dumps({"phase":phase,"nodes":rows,"retained":state["retained"],"output":str(ROOT/OUTPUT)}),file=sys.stderr)
                return 1
        verified=list(pool.map(lambda item:invoke(item,"verify"),items))
        assert all(r["verified"]==528 for r in verified)
    print(json.dumps({"revision":"df20b3b2223e58b50d7fbedf770e290b726dd3aa","verified_cases":528,
        "nodes":len(nodes),"retained":state["retained"],"previous_launcher_seconds":[r["elapsed_s"] for r in state["prior"]],
        "csv":str(ROOT/OUTPUT/"nightly-case-status.csv")}))
    return 0


def bridge():
    from connection import connect, inputs
    from dispatch_run import ROOT
    args,_=inputs()
    with connect(args) as client:
        client.get_transport().set_keepalive(20)
        entry=ROOT+"/"+OUTPUT+"-controller.py"
        with client.open_sftp() as sftp, sftp.open(entry,"wb") as f:
            f.write(Path(__file__).read_bytes())
        command=shlex.join(["bash","-c",'cd "$1" && exec flock -n controller.lock python3 -Bu "$2" controller',"nightly",ROOT,entry])
        _,out,err=client.exec_command(command,timeout=61000)
        result=out.read()
        if out.channel.recv_exit_status():
            lines=err.read().decode(errors="replace").splitlines()
            print("Candidate resume stopped: "+str(lines[-1:])[:3500],file=sys.stderr)
            return 1
        print(json.dumps(json.loads(result)))
    return 0


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="controller":
        sys.exit(controller())
    if len(sys.argv)>1 and sys.argv[1] in ("survey","seed","work","inspect","verify"):
        print(json.dumps(node(sys.argv[1],sys.argv[2],sys.argv[3] if len(sys.argv)>3 else None)))
    else:
        sys.exit(bridge())
