"""Resume the original 16-case nightly batch and collect job-local signal/clock evidence."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

PRIOR = "results-complete"
CONTROL = "dispatch-ab-31a24aef8f/chunk6144"
PHASE = "mem_split"
PHASES = ("ratio_bs32_128", "pure_bs256_1024", PHASE)


def clock_errors(directory):
    errors = {}
    samples = {}
    for path in sorted(directory.glob("batches/*/rank*.log")):
        rank = int(path.stem[4:])
        for line in path.read_text(errors="replace").splitlines():
            if line.startswith("FAIL "):
                errors.setdefault(line[:110], []).append(rank)
            if "TileXR clock sync invalid sample" in line:
                match = re.search(r"status=(\d+).*?detail=(\d+)", line)
                if match:
                    key = "/".join(match.groups())
                    samples.setdefault(key, set()).add(rank)
    return {"failures": errors, "sample_status_detail": {k:sorted(v) for k,v in samples.items()}}


def setup(root, directory, index):
    import run as bench
    from run_dispatch_nightly import build_matrix
    for name, digest in (
        ("urma_bench", "d33f2cab869d420126339aba41db618c51460e950fedf78e6e43e870ddafc7d8"),
        ("urma_coalesce_kernel.o", "f04ddbaaa9044eed7a803ca6d550f1ac8ddc0548b54347a87d859b99e104cad7"),
    ):
        assert hashlib.sha256((root / "build/urma_sgl" / name).read_bytes()).hexdigest() == digest
    retained = root / PRIOR
    for phase in PHASES[:-1]:
        assert all(bench.is_case_completed(retained / phase, case, index) for case in build_matrix(phase))
        (directory / phase).symlink_to(retained / phase, target_is_directory=True)
    target = directory / PHASE
    target.mkdir()
    pending = []
    for case in build_matrix(PHASE):
        if bench.is_case_completed(retained / PHASE, case, index):
            (target / case.name).symlink_to(retained / PHASE / case.name, target_is_directory=True)
        else:
            pending.append(case)
    assert [case.mesh_transport for case in pending] == ["all_mem_chunk" + str(n) for n in range(6400, 10241, 256)]
    assert all(case.bs == 64 and case.row_bytes == 10240 for case in pending)
    return {"pending": len(pending), "control_clock": clock_errors(root / CONTROL)}


def launch(root, directory, index, leader):
    argv = [sys.executable, "-Bu", "src/tools/urma_coalesce_bench/run_dispatch_nightly.py",
            "--phase", PHASE, "--build", "build/urma_sgl", "--output", str(directory),
            "--comm-ip", leader, "--port", "38710", "--node-index", str(index),
            "--devices", *map(str, range(8)), "--resume", "--max-cases-per-batch", "16"]
    tracer = shutil.which("strace")
    if tracer:
        options = [tracer, "-tt", "-e", "trace=none", "-e", "signal=SIGTERM", "-o"]
        check = subprocess.run(options + [str(directory / "trace-check.log"), "/bin/true"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if check.returncode == 0:
            argv = options + [str(directory / "launcher-signals.log")] + argv
    os.execvp(argv[0], argv)


def inspect(root, directory, index):
    import run as bench
    from run_dispatch_nightly import build_matrix
    phase_root = directory / PHASE
    bat = phase_root / "batches/qp8_4_part001"
    logfiles = list(bat.glob("rank*.log"))
    receipt = directory / "launcher" / PHASE
    sigfile = directory / "launcher-signals.log"
    signals = []
    if sigfile.is_file():
        for line in sigfile.read_text(errors="replace").splitlines():
            if "--- SIGTERM" in line:
                signals.append({k:v for k,v in re.findall(r"\b(si_pid|si_code)=([A-Z_0-9]+)",line)})
    data = {"elapsed_s":round((receipt / "exit").stat().st_mtime-(receipt / "pid").stat().st_mtime, 2),
            "traced_launcher":sigfile.is_file(), "signals":signals[:4],
            "rank_logs":len(logfiles), "nonempty":sum(p.stat().st_size>0 for p in logfiles),
            "phase_clock":clock_errors(phase_root)}
    statefile = phase_root / f"resume_state_node{index}.json"
    if statefile.exists():
        state = json.loads(statefile.read_text())
        data["batch_state"] = {k:state.get(k) for k in ("total","ran_passed","ran_failed","skipped_completed","remaining")}
    rows = []
    counts = {}
    for phase in PHASES:
        counts[phase] = 0
        for case in build_matrix(phase):
            folder = directory / phase
            ok = bench.is_case_completed(folder, case, index)
            latency = bandwidth = ""
            if ok and index == 0:
                result = json.loads((folder / case.name / "result.json").read_text())
                latency = result["slowest_rank_us"]["p50"]
                bandwidth = result["bandwidth_gb_s_per_rank"]["total"]["p50"]
                assert (result["world"],result["warmup"],result["samples"],len(result["rounds"])) == (64,5,5,5)
                assert all(math.isfinite(x) and x>0 for x in (latency,bandwidth))
            counts[phase] += ok
            rows.append((phase,case.name,"passed" if ok else "incomplete",latency,bandwidth))
    data["counts"] = counts
    if index == 0:
        with (directory / "nightly-case-status.csv").open("x", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(("phase","case","status","slowest_rank_p50_us","total_p50_GB_s_per_rank"))
            writer.writerows(rows)
    return data


def jump():
    from dispatch_cluster import ROOT, idle_node, node_command, read_nodes, remote, run_node_phase
    source = sys.stdin.buffer.read()
    nodes = read_nodes()
    out = "results-signal-" + uuid.uuid4().hex[:10]
    entry = out + "/audit.py"
    def prepare(item):
        i, node = item
        remote(node, node_command('mkdir -m 700 -- "$1" && cat > "$2"',out,entry),input=source,capture_output=True)
        r = remote(node,node_command('exec python3 -B "$@"',entry,"setup",out,i),capture_output=True)
        return json.loads(r.stdout)
    def run_and_inspect(item):
        i, node = item
        code = run_node_phase(node,out,PHASE,["timeout","-k","20","600","python3","-Bu",entry,"launch",out,str(i),nodes[0]])
        r = remote(node,node_command('exec python3 -B "$@"',entry,"inspect",out,i),capture_output=True)
        return {"exit":code,**json.loads(r.stdout)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        items = list(enumerate(nodes))
        prepared = list(pool.map(prepare, items))
        report = {"output":str(ROOT/out),"control":[x["control_clock"] for x in prepared]}
        ready = 0
        deadline = time.monotonic()+240
        while time.monotonic() < deadline:
            states = list(pool.map(idle_node,nodes))
            ready = ready+1 if states == ["idle"]*8 else 0
            if ready == 2:
                break
            time.sleep(5)
        if ready == 2:
            report["nodes"] = list(pool.map(run_and_inspect,items))
        else:
            report["idle_wait"] = states
    print(json.dumps(report))


def bridge():
    from connection import connect, inputs
    from dispatch_run import ROOT
    args, _ = inputs()
    source = Path(__file__).read_bytes()
    with connect(args) as client:
        client.get_transport().set_keepalive(20)
        with client.open_sftp() as sftp:
            remote_entry = ROOT + "/signal-batch-" + uuid.uuid4().hex[:10] + ".py"
            with sftp.open(remote_entry,"wb") as dst:
                dst.write(source)
        argv = ["bash","-c",'cd "$1" && exec flock -n controller.lock python3 -Bu "$2" jump',"nightly",ROOT,remote_entry]
        stdin, stdout, stderr = client.exec_command(shlex.join(argv), timeout=1080)
        stdin.write(source)
        stdin.channel.shutdown_write()
        buf = stdout.read()
        if stdout.channel.recv_exit_status():
            last = stderr.read().decode(errors="replace").splitlines()
            raise RuntimeError("Signal-batch controller failed: "+str(last[-1:])[:190])
        report = json.loads(buf)
        print(json.dumps(report))
        nodes = report.get("nodes",[])
        if len(nodes)==8 and all(n["exit"]==0 and sum(n["counts"].values())==528 for n in nodes):
            return 0
        # Direct EXEC retains stdout locally when the command exits nonzero.
        brief = {"output":report["output"], "idle_wait":report.get("idle_wait"),
                 "control_clock":report["control"][0], "exits":[n["exit"] for n in nodes],
                 "leader":nodes[:1], "signals":[n["signals"] for n in nodes]}
        print(json.dumps(brief)[:3200],file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1].startswith("--"):
        sys.exit(bridge())
    if sys.argv[1] == "jump":
        jump()
    else:
        mode, output, index, *extra = sys.argv[1:]
        root = Path.cwd()
        sys.path.insert(0, str(root/"src/tools/urma_coalesce_bench"))
        result = {"setup":setup,"launch":launch,"inspect":inspect}[mode](root,root/output,int(index),*extra)
        print(json.dumps(result))
