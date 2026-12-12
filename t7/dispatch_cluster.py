"""On the jump host, stage one verified build and run the branch's three EP64 phases."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from t7_launch import read_nodes, ssh

ROOT = Path(__file__).resolve().parent
PHASES = (("ratio_bs32_128", 378), ("pure_bs256_1024", 54), ("mem_split", 96))
BUILD = Path("/var/tmp/tilexr-dispatch-9e2917e9-8d90bdcbc22a")
REV = "8d90bdcbc22a820deadccec80914555d83c454c1"

def remote(node, argv, **kwargs):
    return subprocess.run(ssh(node, argv), check=True, timeout=kwargs.pop("timeout", 180), **kwargs)

ENV = """set -eo pipefail
cd "$1"
shift
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ATTACH_EXISTING_RA=1
export TILEXR_CLOCK_TRANSPORT=mte
export TILEXR_CLOCK_DRIFT_WINDOW_US=10000000
"""

def node_command(script, *args):
    return ["bash", "-c", ENV + script, "dispatch", ROOT, *args]

def stage(nodes, pool, reuse_staged):
    archive = ROOT / "runtime.tar.gz"
    info = remote(nodes[0], ["bash", "-c",
        'cd "$1" && test "$(cat build.ok)" = "$2" && sha256sum dispatch-runtime.tar.gz',
        "verify", BUILD, REV], capture_output=True)
    digest = info.stdout.decode().split()[0]
    if not reuse_staged:
        with archive.open("xb") as stream:
            remote(nodes[0], ["cat", BUILD / "dispatch-runtime.tar.gz"], stdout=stream)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
        raise RuntimeError("Archive verification failed on jump host")
    def deploy(node):
        if not reuse_staged:
            remote(node, ["mkdir", "-m", "700", ROOT])
            with archive.open("rb") as stream:
                remote(node, node_command("cat > runtime.tar.gz"), stdin=stream, capture_output=True)
        script = """test ! -e results
echo "$1  runtime.tar.gz" | sha256sum -c - >/dev/null
tar -xzf runtime.tar.gz
sha256sum -c artifacts.sha256 >/dev/null
ldd build/urma_sgl/urma_bench > runtime-deps.log
if grep -q 'not found' runtime-deps.log; then exit 1; fi
for lib in libtile-comm.so libtilexr-diagnostics.so; do
    resolved=$(awk -v name="$lib" '$1 == name && $2 == "=>" {print $3}' runtime-deps.log)
    packaged=$(find install/lib64 install/lib -name "$lib" -print -quit 2>/dev/null || true)
    test -n "$resolved" && test -n "$packaged"
    cmp -- "$resolved" "$packaged"
done
"""
        remote(node, node_command(script, digest), capture_output=True)
    list(pool.map(deploy, nodes))

def idle_node(node):
    try:
        probe = remote(node, ["/usr/local/sbin/npu-smi", "info"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    table = probe.stdout.decode(errors="replace").partition("Process id")[2]
    empty = {int(i) for i in re.findall(r"No running processes found in NPU\s+(\d+)\b", table)}
    if empty == set(range(8)):
        return "idle"
    if re.search(r"(?m)^\|\s*\d+\s*\|\s*[1-9]\d*\s*\|", table):
        return "busy"
    return "unknown"

def wait_idle(nodes, pool, phase):
    last = None
    consecutive = 0
    deadline = time.monotonic() + 12 * 3600
    while time.monotonic() < deadline:
        states = list(pool.map(idle_node, nodes))
        if states != last:
            with (ROOT / "occupancy.jsonl").open("a") as stream:
                print(json.dumps({"time": time.time(), "phase": phase, "states": states}), file=stream)
            last = states
        consecutive = consecutive + 1 if all(s == "idle" for s in states) else 0
        if consecutive == 2:
            return
        time.sleep(5)
    raise TimeoutError("Idle watch expired for " + phase)

def checkpoint(state):
    temp = ROOT / "status.tmp"
    temp.write_text(json.dumps(state))
    temp.replace(ROOT / "status.json")

def run_node_phase(node, output, phase, args):
    # Keep the exit receipt and console output on the node for short, reconnectable SSH polls.
    directory=output+"/launcher/"+phase
    launch = """mkdir -p "$(dirname "$1")"
mkdir -- "$1"
work=$1
shift
nohup bash -c 'work=$1; shift; timeout -k 30 8h "$@"; code=$?; echo "$code" > "$work/exit.tmp"; mv "$work/exit.tmp" "$work/exit"' nightly "$work" "$@" >"$work/console.log" 2>&1 </dev/null &
echo "$!" > "$work/pid"
"""
    remote(node,node_command(launch,directory,*args),capture_output=True,timeout=25)
    deadline=time.monotonic()+8*3600+90
    while time.monotonic()<deadline:
        try:
            status=remote(node,["bash","-c",
                'if test -f "$1/exit"; then cat "$1/exit"; elif kill -0 "$(cat "$1/pid")" 2>/dev/null; then echo running; else echo missing; fi',
                "nightly-status",ROOT/directory],capture_output=True,timeout=20).stdout.strip()
        except (OSError,subprocess.SubprocessError):
            time.sleep(5)
            continue
        if status.isdigit():
            return int(status)
        if status!=b"running":
            raise RuntimeError(f"{node} lost the node launcher for {phase} without an exit receipt")
        time.sleep(8)
    raise TimeoutError(f"Nightly phase {phase} exceeded the node monitoring window on {node}")

def run(reuse_staged, resume_cases):
    nodes = read_nodes()
    summaries = {}
    output = "results-resume" if resume_cases else "results"
    with ThreadPoolExecutor(max_workers=8) as pool:
        if resume_cases:
            from dispatch_prepare_resume import prepare
            prior_state=json.loads((ROOT/"status.json").read_text())
            phase=prior_state["phase"]
            positions=[name for name,_ in PHASES]
            position=positions.index(phase)
            outputs=("results","results-resume","results-final","results-complete")
            previous,output=outputs[position:position+2]
            summaries=prior_state["completed"]
            expected={name:{"passed":count,"participating_nodes":len(nodes)} for name,count in PHASES[:position]}
            if summaries!=expected:
                raise RuntimeError("Completed phase evidence differs from the nightly plan")
            checkpoint({"state":"recovering_case_results","phase":phase,"completed":summaries})
            recovered=prepare(nodes,pool,phase,previous,output)
            if summaries:
                def link_completed(node):
                    for name in summaries:
                        remote(node,node_command('test -s "$1/$3/resume_state_node$4.json" && ln -s "../$1/$3" "$2/$3"',
                                       previous,output,name,nodes.index(node)),capture_output=True)
                list(pool.map(link_completed,nodes))
            (ROOT/"recovery.json").write_text(json.dumps({"phase":phase,"validated_cases":recovered,"output":output}))
        else:
            checkpoint({"state": "staging"})
            stage(nodes, pool, reuse_staged)
        for phase_index, (phase, count) in enumerate(PHASES):
            if phase in summaries:
                continue
            checkpoint({"state": "waiting_for_idle", "phase": phase, "completed": summaries})
            wait_idle(nodes, pool, phase)
            checkpoint({"state": "running", "phase": phase, "completed": summaries})
            def worker(item):
                index, node = item
                args = ["python3", "-B", "-u", "src/tools/urma_coalesce_bench/run_dispatch_nightly.py",
                        "--phase", phase, "--build", "build/urma_sgl", "--output", output,
                        "--comm-ip", nodes[0], "--port", str(38110 + phase_index * 300),
                        "--node-index", str(index), "--devices", *map(str, range(8))]
                if resume_cases:
                    args.extend(["--resume", "--max-cases-per-batch", "16"])
                if output in ("results-final","results-complete"):
                    return run_node_phase(node,output,phase,args)
                command = ssh(node, node_command('exec timeout -k 30 8h "$@"', *args))
                command[1:1] = ["-o","ServerAliveInterval=15","-o","ServerAliveCountMax=4"]
                with (ROOT / f"{output}-{phase}-node{index}.log").open("wb") as log:
                    p = subprocess.run(command,
                                       stdout=log, stderr=subprocess.STDOUT, timeout=28920)
                return p.returncode
            codes = list(pool.map(worker, enumerate(nodes)))
            def evidence(item):
                i, node = item
                data = remote(node, ["cat", ROOT / output / phase / f"resume_state_node{i}.json"],
                              capture_output=True).stdout
                return json.loads(data)
            if any(codes):
                checkpoint({"state": "failed", "phase": phase, "codes": codes, "completed": summaries})
                raise RuntimeError(f"{phase} node exit codes {codes}, see logs in {ROOT}")
            records = list(pool.map(evidence, enumerate(nodes)))
            if not all(s["total"] == s["ran_passed"] + s["skipped_completed"] == count and s["remaining"] == s["ran_failed"] == 0
                       for s in records):
                raise RuntimeError("Incomplete rank evidence in " + phase)
            summaries[phase] = {"passed": count, "participating_nodes": len(records)}
    checkpoint({"state": "passed", "revision": REV, "completed": summaries,
                "leader_results": str(ROOT/output), "warmup": 5, "samples": 5})

if __name__ == "__main__":
    run("--reuse-staged" in sys.argv[1:], "--resume-cases" in sys.argv[1:])
