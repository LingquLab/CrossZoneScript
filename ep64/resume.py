import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import statistics
import subprocess
import time
from pathlib import Path, PurePosixPath

import paramiko

parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
cfg = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8-sig"))
old = cfg["source_run"]
root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
job = root / cfg["run"]
candidate = cfg["candidate"]
base = cfg["base"]
hosts = cfg["nodes"]
tokens = cfg["bs"]
ratios = cfg["ratios"]
remote = "/tmp/dg-" + cfg.get("built_run", cfg["run"])
source = "/tmp/dg-" + cfg["source_dir"]
run_output = "/tmp/dg-" + cfg["run"]
baseline_source = "/tmp/dg-" + cfg.get("baseline_build", cfg.get("built_run", cfg["run"])) + "/base"
q = shlex.quote
job.mkdir(parents=True, exist_ok=True)
st = {"candidate": candidate, "base": base, "latency_us": {}, "timer": {}, "correctness": {}}

def record(stage, detail=None):
    st.update(stage=stage, detail=detail, time=time.time())
    tmp = job / "state.tmp"
    tmp.write_text(json.dumps(st), encoding="utf-8")
    os.replace(tmp, job / "state.json")

def run_node(i, shell, seconds, upload=None):
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8",
           cfg["user"] + "@" + hosts[i], shell]
    cmd = shlex.join(ssh)
    if upload:
        cmd += " < " + q(upload)
    ch = client.get_transport().open_session(timeout=15)
    try:
        ch.set_combine_stderr(True)
        ch.settimeout(seconds)
        ch.exec_command(cmd)
        output = ch.makefile("rb").read().decode("utf-8", "replace")
        return ch.recv_exit_status(), output
    finally:
        ch.close()

def docker(script, feed=False):
    return shlex.join(["docker", "exec", *(["-i"] if feed else []), cfg["container"], "bash", "-lc", script])


def observe_termination(command):
    query = ["timeout", "8", "docker", "events", "--filter", "type=container",
             "--filter", "container="+cfg["container"]]
    for action in ("kill", "stop", "die", "oom", "restart"):
        query.extend(["--filter", "event="+action])
    query.extend(["--format", 'container_event={{.Action}} signal={{index .Actor.Attributes "signal"}} exit={{index .Actor.Attributes "exitCode"}}'])
    return "\n".join(["started=$(date +%s)", "rc=0", command+" || rc=$?", 'if [ "$rc" -eq 143 ]; then',
                      "query_rc=0", shlex.join(query)+' --since "$started" --until "$(( $(date +%s) + 1 ))" || query_rc=$?',
                      'echo "container_event_query_rc=$query_rc"', "fi", 'exit "$rc"'])

def many(fun):
    with concurrent.futures.ThreadPoolExecutor(len(hosts)) as pool:
        return list(pool.map(fun, range(len(hosts))))

def checked(name, rows):
    failures = []
    for i, (rc, output) in enumerate(rows):
        if rc:
            (job / f"{name}-{i}.log").write_text(output, encoding="utf-8")
            lines = [s[:340] for s in output.splitlines() if re.search(r"worker_phase=|fatal error|error:|undefined reference|ModuleNotFound|RuntimeError|Error:|missing|not found|failed|No such file|timed out", s, re.I)]
            failures.append({"node": i, "rc": rc, "diagnostic": (lines[:3] or ["see worker.log"])})
    if failures:
        record("failed:" + name, failures)
        phases = [s for f in failures for s in f["diagnostic"] if s.startswith("worker_phase=")]
        raise RuntimeError(name + " failed on " + str([f["node"] for f in failures]) + ("; " + phases[0] if phases else ""))
    return [out for _, out in rows]

def baseline_archive():
    repo = root / old / "repo"
    path = job / "base.tar.gz"
    def git(*args, check=True):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=100, check=check,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    assert git("rev-parse","HEAD").stdout.decode().strip() == candidate
    if git("cat-file","-e",base+"^{commit}",check=False).returncode:
        url = git("remote","get-url","origin").stdout.decode().strip()
        git("-c",f"http.{url}.sslVerify=false","fetch","--depth=1","origin",base,check=False)
    if not git("cat-file","-e",base+"^{commit}",check=False).returncode:
        for pathspec in ("third-party/deep-jit","third-party/magic_enum"):
            assert git("rev-parse",base+":"+pathspec).stdout == git("rev-parse",candidate+":"+pathspec).stdout
        git("-c","core.autocrlf=false","archive","--format=tar.gz","--prefix=base/","--output="+str(path),base)
    else:
        subprocess.run(["curl.exe","--fail","--location","--silent","--show-error","--insecure","--proxy-insecure",
                        "--connect-timeout","12","--max-time","90","--output",str(path),cfg["base_archive_url"]],
                       check=True,timeout=100,capture_output=True)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == cfg["base_archive_sha256"]
    return path

def connect():
    endpoint = cfg["jump"]
    port = cfg["port"]
    location = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / f"ep64-{endpoint}-{port}.ssh.xml"
    ps = "$c=Import-Clixml -LiteralPath $env:EP64_CRED_PATH; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); [Console]::Write($c.GetNetworkCredential().Password)"
    pw = subprocess.check_output(["powershell.exe","-NoProfile","-NonInteractive","-Command",ps],
                                 env={**os.environ,"EP64_CRED_PATH":str(location)},stderr=subprocess.DEVNULL,timeout=15).decode()
    c = paramiko.SSHClient()
    c.load_system_host_keys()
    known = Path(os.environ.get("ProgramData","C:/ProgramData"))/"ssh/ssh_known_hosts"
    if known.is_file():
        c.load_system_host_keys(str(known))
    c.connect(endpoint,port=port,username=cfg["user"],password=pw,look_for_keys=False,allow_agent=False,
              timeout=12,auth_timeout=12,banner_timeout=12)
    c.get_transport().set_keepalive(20)
    return c

PROBE = r"""set -eu
probe_dir=$(mktemp -d)
trap 'rm -f "$probe_dir"/dev-?; rmdir "$probe_dir"' EXIT
for dev in {0..7}; do
    (LC_ALL=C timeout 5 npu-smi info -t proc-mem -i "$dev" > "$probe_dir/dev-$dev") & pids[dev]=$!
done
busy=0
for dev in {0..7}; do
    if ! wait "${pids[dev]}"; then busy=unknown; continue; fi
    if grep -Eiq 'Process id[[:space:]]*:' "$probe_dir/dev-$dev"; then
        busy=1
    elif ! grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$dev([[:space:]]|$)" "$probe_dir/dev-$dev"; then
        busy=unknown
    fi
done
echo "$busy"
"""

def wait_free(label):
    record("waiting-for-64-cards", label)
    command = shlex.join(["bash","-c",PROBE])
    def poll(i):
        try:
            probe = ("TMPDIR=/dev/shm " + command) if str(i) in cfg.get("worker_paths", {}) else command
            rc, output = run_node(i, probe, 16)
        except (OSError, EOFError, paramiko.SSHException):
            return "unknown"
        last = output.rstrip().rsplit("\n", 1)[-1].strip()
        return last if rc == 0 and last in ("0","1") else "unknown"
    while True:
        start = time.monotonic()
        states = many(poll)
        busy = [i for i, value in enumerate(states) if value == "1"]
        unknown = [i for i, value in enumerate(states) if value == "unknown"]
        if not busy and not unknown:
            return
        record("waiting-for-64-cards", {"next":label,"busy_nodes":busy,"unknown_nodes":unknown})
        time.sleep(max(0, 5-(time.monotonic()-start)))

COLLECT = r"""import csv, gzip, hashlib, json, math, re, sys
from collections import defaultdict
from pathlib import Path
folder, mode, node, *batches = sys.argv[1:]
answer = {}
for n, batch in enumerate(map(int,batches),1):
    case, = Path(folder).glob(f'case*_bs{batch}_shared1')
    group = {}
    for r in range(int(node)*8, int(node)*8+8):
        prefix = case/f'rank{r:04d}'
        if mode == 'latency':
            with open(str(prefix)+'_msprof.csv', newline='') as f: data = list(csv.DictReader(f))
            assert [int(v['iteration']) for v in data]==list(range(1,31))
            times = [float(v['duration_us']) for v in data]
            assert all(math.isfinite(v) and v>0 for v in times)
            clocks=json.loads(Path(str(prefix)+'_clock_samples.json').read_text())
            releases=[v['reference_cycle'] for v in clocks['samples']]
            assert clocks['clock_align'] and clocks['timer']==0 and len(releases)==len(times)
            group[r]=[times,hashlib.sha256(json.dumps(releases).encode()).hexdigest()]
        else:
            selected={'AIV_COMBINE_URMA_SEND','AIV_COMBINE_CQE_WAIT','AIV_COMBINE_MTE_DRAIN','AIV_FINAL_REDUCE_POLL','AIV_REDUCE_ISSUE','AIC_GMM2_WAIT','AIV_SWIGLU_TILE','AIV_COMBINE_BLOCK'}
            lanes=defaultdict(float)
            starts=[]; ends=[]
            rows=defaultdict(int); last={}; reduce_starts={}; first_payload=[]
            timer_csv=Path(str(prefix)+'_timer.csv')
            with (timer_csv.open(newline='') if timer_csv.exists() else gzip.open(str(timer_csv)+'.gz','rt',newline='')) as f:
                for v in csv.DictReader(f):
                    family=v['family']; a=int(v['start_cycle']); b=int(v['end_cycle'])
                    if family=='KERNEL_TIMING': starts.append(a);ends.append(b)
                    if family in selected: lanes[(family,v['core'],v['lane'])]+=(b-a)/1000
                    if family in ('AIV_DISPATCH_BLOCK','AIV_COMBINE_BLOCK'):
                        rows[family]+=int(v.get('rows') or 0)
                    if family in ('AIV_COMBINE_BLOCK','AIV_COMBINE_URMA_SEND'):
                        first_payload.append(a)
                    if family in ('AIV_COMBINE_BLOCK','AIV_COMBINE_URMA_SEND','AIV_COMBINE_CQE_WAIT',
                                  'AIV_COMBINE_MTE_DRAIN','AIV_COMBINE_WAIT','AIV_SHARED_GMM2_WAIT',
                                  'AIC_GMM2_ISSUE','AIV_FINAL_REDUCE_POLL'):
                        label=family+'-'+v['lane']
                        last[label]=max(last.get(label,b),b)
                        if family=='AIV_FINAL_REDUCE_POLL': reduce_starts[label]=max(reduce_starts.get(label,a),a)
            assert starts and ends
            group[r]={'rank':r,'span_us':(max(ends)-min(starts))/1000,'max_core_sum_us':{family:round(max((v for (f,_,_),v in lanes.items() if f==family),default=0),3) for family in sorted(selected)}}
            group[r]['rows']=dict(rows)
            traffic = Path(str(prefix) + '_combine_traffic.json')
            if traffic.is_file():
                group[r]['traffic'] = json.loads(traffic.read_text())
            routes = Path(str(prefix) + '_tail_routes.json')
            if routes.is_file():
                group[r]['tail_routes'] = json.loads(routes.read_text())
            group[r]['last_end_us']={label:round((b-min(starts))/1000,3) for label,b in last.items()}
            group[r]['last_reduce_start_us']={label:round((a-min(starts))/1000,3) for label,a in reduce_starts.items()}
            trace=Path(str(prefix)+'_timer.json')
            with (trace.open() if trace.exists() else gzip.open(str(trace)+'.gz','rt')) as f:
                meta=json.load(f)['metadata']
            alignment=meta['clock_alignment']
            group[r]['timer_protocol'] = meta['timer_protocol']
            assert alignment and 'release_skew_cycles' in alignment and meta['cycles_per_us']==1000
            correction=alignment['offset_cycles']-alignment['reference_cycle']
            group[r]['aligned']={'reference':alignment['reference_cycle'],
                                 'first_send':min(first_payload)+correction if first_payload else None,
                                 'kernel_end':max(ends)+correction,
                                 'last':{name:t+correction for name,t in last.items()}}
    answer[batch]=group
print(json.dumps(answer))
"""

def check_reference(kind):
    return (kind == "check" or (kind == "latency" and cfg.get("check_before_timing")) or
            (kind == "timer" and cfg.get("check_during_timer")))

def worker_args(kind, pct, bs, output, routing="balanced"):
    if routing not in ("balanced", "skew", "uniform"):
        raise ValueError(f"Unknown routing mode: {routing}")
    argv = [cfg["python"],"tests/test_mega_moe.py","--num-processes","8","--hidden","5120","--intermediate-hidden","2304",
            "--num-experts","384","--num-topk","6","--num-shared-experts","1","--activation-clamp","10","--routing",routing,
            "--low-latency","1","--clock-align","1","--num-tokens",*map(str,bs)]
    if pct == "native-mte":
        argv += ["--combine-policy", "mte"]
    elif pct is not None:
        argv += ["--remote-mte-percent",str(pct)]
    if check_reference(kind):
        argv += ["--skip-prof","--skip-baseline-timing","--num-correctness-tests","2"]
        if kind == "latency":
            argv += ["--measure-timer","--samples-dir",output]
        elif kind == "timer":
            argv += ["--timer-dir", output]
        return argv
    if kind == "timer":
        return argv+["--skip-baseline","--skip-prof","--timer-dir",output]
    return argv+["--skip-baseline","--skip-prof","--measure-timer","--samples-dir",output]

WORKER_PHASE = r"""import json, re, sys, time
from pathlib import Path
log = Path(sys.argv[1])
if not log.is_file():
    print('worker_phase=' + json.dumps({'log_exists': False}))
    raise SystemExit(0)
with log.open('rb') as stream:
    head = stream.read(65536).decode(errors='replace')
    stream.seek(max(0, log.stat().st_size - 65536))
    tail = stream.read().decode(errors='replace')
text = head if log.stat().st_size <= 65536 else head + '\n' + tail
passed = bool(re.search(r'\bPASS\s*$', text, re.M))
entered = bool(re.search(r'\[\s*\d+/\d+\].*?tokens=', text))
phase = ('reference_passed' if passed else 'case_entered' if entered else
         'parent_initialized' if 'Initializing ' in text else 'before_parent_marker')
numbers = dict(phase=phase, bytes=log.stat().st_size)
if len(sys.argv) > 2:
    numbers.update(rc=int(sys.argv[2]), seconds=int(time.time()) - int(sys.argv[3]))
print('worker_phase=' + json.dumps(numbers))
"""

VERIFY_HEADER = r"""import hashlib, sys
from pathlib import Path

root = Path('deep_gemm/include/deep_gemm')
names = ('mega_moe.hpp', 'simd/mega_moe.hpp', 'scheduler/mega_moe.hpp', 'comm/mega_moe.hpp', 'layout/mega_moe.hpp')
assert len(sys.argv[1:]) in (1, 2, 3, 5)
for name, expected in zip(names, sys.argv[1:]):
    header = (root / name).read_bytes()
    digest = hashlib.sha256(header.replace(b'\r\n', b'\n')).hexdigest()
    if digest != expected:
        raise SystemExit(f'{name} verification failed: expected {expected}, got {digest}')
"""

TIMER_TRAFFIC_DRIVER = r"""from pathlib import Path
import sys
driver = Path(sys.argv[1]).read_text(encoding='utf-8')
anchor = '                        count = export_trace(timer.cpu().numpy(), trace_dir, rank=rank, clock_alignment=alignment)'
if driver.count(anchor) != 1:
    raise ValueError('Cannot locate timer export in the pinned benchmark driver')
capture = '''
                        counts = case.buffer.expert_recv_count.cpu()
                        total_rows = int(counts.sum())
                        self_rows = int(counts[rank].sum())
                        (trace_dir / f'rank{rank:04d}_combine_traffic.json').write_text(json.dumps(dict(
                            rank=rank, routing=args.routing, total_rows=total_rows, self_rows=self_rows,
                            row_bytes=2 * case.buffer.hidden)), encoding='utf-8')
'''
if sys.argv[3:] == ['tail-block']:
    capture += '''
                        import csv
                        from collections import Counter
                        by_block = {family: Counter() for family in ('AIV_DISPATCH_BLOCK', 'AIV_COMBINE_BLOCK')}
                        with (trace_dir / f'rank{rank:04d}_timer.csv').open(newline='') as stream:
                            for event in csv.DictReader(stream):
                                if event['family'] in by_block:
                                    by_block[event['family']][int(event['m_block'])] += int(event['rows'])
                        actual_urma = case.buffer._combine_urma_rows.cpu()
                        assert (actual_urma >= 0).all()
                        (trace_dir / f'rank{rank:04d}_tail_routes.json').write_text(json.dumps(dict(
                            dispatched=by_block['AIV_DISPATCH_BLOCK'], mte=by_block['AIV_COMBINE_BLOCK'],
                            urma=int(actual_urma.sum()))), encoding='utf-8')
'''
Path(sys.argv[2]).write_text(driver.replace(anchor, anchor + capture), encoding='utf-8')
"""

def node_output(i):
    return cfg.get("worker_paths", {}).get(str(i), {}).get("output", run_output)


def sample(kind, pct, bs, label=None, checkout=None, candidate_cache=None, kernel_sha256=None, routing="balanced"):
    label = label or ("upstream" if pct is None else "mte"+str(pct))
    tag = kind+"-"+label
    default_checkout = checkout or (source if pct is not None else baseline_source)
    wait_free(tag)
    record("running:"+tag,bs)
    def worker(i):
        paths = cfg.get("worker_paths", {}).get(str(i), {})
        output = node_output(i) + "/" + tag
        where = paths.get("checkouts", {}).get(label, default_checkout)
        setup = ["export TMPDIR=" + q(paths["tmpdir"]) + " PYTHONDONTWRITEBYTECODE=1"] if paths else []
        env = f"export MASTER_ADDR={q(hosts[0])} MASTER_PORT={int(cfg['master_port'])} WORLD_SIZE={len(hosts)} RANK={i} EP_DISABLE_BARRIER_PROFILING=0"
        cache = paths.get("caches", {}).get(label, candidate_cache)
        env += " DG_JIT_CACHE_DIR=" + q(cache or remote + ("/jit-base" if pct is None else "/jit-candidate"))
        if label in cfg.get("last_block_mte_percent", {}):
            percent = cfg["last_block_mte_percent"][label]
            assert percent in (0, 50, 100)
            env += f" DG_LAST_BLOCK_MTE_PERCENT={percent}"
        args = worker_args(kind,pct,bs,output,routing)
        verify = ":"
        if kernel_sha256:
            assert re.fullmatch(r"[0-9a-f]{64}", kernel_sha256)
            digests = [kernel_sha256]
            if "simd_headers" in cfg:
                simd_digest = cfg["simd_headers"][kernel_sha256]
                assert re.fullmatch(r"[0-9a-f]{64}", simd_digest)
                digests.append(simd_digest)
                if "scheduler_headers" in cfg:
                    scheduler_digest = cfg["scheduler_headers"][kernel_sha256]
                    assert re.fullmatch(r"[0-9a-f]{64}", scheduler_digest)
                    digests.append(scheduler_digest)
                    if "progress_headers" in cfg:
                        progress = cfg["progress_headers"][kernel_sha256]
                        assert len(progress) == 2 and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in progress)
                        digests.extend(progress)
            verify = shlex.join([cfg["python"], "-c", VERIFY_HEADER, *digests])
        log = output + "/worker.log"
        phase = shlex.join([cfg["python"], "-c", WORKER_PHASE, log])
        launch = shlex.join(args)
        prepare_driver = ":"
        driver_builder = None
        if label in cfg.get("split_snapshot_cases", []):
            assert kind == "check" and routing == "balanced"
            env += " DG_SPLIT_SNAPSHOT_DIR=" + q(output) + " OMP_NUM_THREADS=1"
            driver_builder = Path(__file__).with_name("split_snapshot_driver.py").read_text(encoding="utf-8")
        elif cfg.get("routing_fixture") == "expert-boundaries":
            assert kind == "check" and routing == "skew"
            driver_builder = Path(__file__).with_name("expert_boundary_driver.py").read_text(encoding="utf-8")
        elif kind == "timer":
            driver_builder = TIMER_TRAFFIC_DRIVER
        if driver_builder is not None:
            # Keep __file__ next to the original driver's resources for spawned workers.
            mode = " tail-block" if kind == "timer" and label in cfg.get("last_block_mte_percent", {}) else ""
            driver_dir = paths.get("timer_tests", "tests") if kind == "timer" else "tests"
            template = q(driver_dir + "/ep64_traffic_XXXXXXXX.py")
            prepare_driver = "\n".join(["timer_driver=$(mktemp " + template + ")",
                                        """trap 'rm -f -- "$timer_driver"' EXIT""",
                                        shlex.join([args[0], "-c", driver_builder, args[1]]) + ' "$timer_driver"' + mode])
            launch = q(args[0]) + ' "$timer_driver" ' + shlex.join(args[2:])
        command = "\n".join(["set -e",*setup,"cd "+q(where),runtime_env,verify,env,"export PYTHONUNBUFFERED=1","mkdir -p "+q(output),prepare_driver,
                            "started=$(date +%s)",
                            "timeout -k 18 2100 "+launch+" >"+q(log)+" 2>&1 || { rc=$?; "+phase+' "$rc" "$started"; tail -35 '+q(log)+'; exit "$rc"; }'])
        if check_reference(kind):
            command += "\n" + "test \"$(grep -Ec '(^|[[:space:]])PASS[[:space:]]*$' "+q(log)+")\" -eq "+str(len(bs))
        if kind!="check":
            command += "\n"+shlex.join([cfg["python"],"-c",COLLECT,output,kind,str(i),*map(str,bs)])
            command += "\n"+shlex.join(["find",output,"-type","f","(","-name","*timer.json","-o","-name","*timer.csv","-o","-name","msprof_*.json",")","-exec","gzip","-1","--","{}","+"])
        launch_on_node = docker(command)
        if cfg.get("observe_worker_termination"):
            launch_on_node = observe_termination(launch_on_node)
        return run_node(i,launch_on_node,2400)
    outputs = checked(tag,many(worker))
    if check_reference(kind):
        st["correctness"][label]={"reference":"DeepEP + grouped GEMMs", "ranks":len(hosts)*8,"bs":bs,"routing":routing}
    if kind != "check":
        st["timer" if kind=="timer" else "latency_us"][label]=summarize(kind,bs,outputs,routing,require_traffic=kind=="timer",
                                                                          protocol=11 if cfg.get("matched_bs64_windows") else None)
    if kind == "timer" and cfg.get("matched_bs64_windows"):
        for batch in cfg.get("core_window_batches", [64]):
            if batch in bs:
                st["timer"][label][batch]["core_windows"] = matched_windows(tag, batch)
    record("finished:"+tag,bs)

def matched_windows(tag, batch):
    from receive_overlap import summarize as summarize_cores
    program = Path(__file__).with_name("receive_overlap.py").read_text(encoding="utf-8")
    def fetch(node):
        folder = node_output(node) + "/" + tag
        command = shlex.join([cfg["python"], "-c", program, "--node", str(node), json.dumps({"sample": folder}), str(batch)])
        return run_node(node, docker(command), 180)
    cores = {}
    for node, output in enumerate(checked("read-core-windows", many(fetch))):
        ranks = json.loads(output.strip().splitlines()[-1])["sample"]
        assert {int(rank) for rank in ranks} == set(range(8 * node, 8 * node + 8))
        for rank, lanes in ranks.items():
            assert {int(core) for core in lanes} == set(range(32))
            cores.update({(int(rank), int(core)): values for core, values in lanes.items()})
    assert len(cores) == 64 * 32
    return summarize_cores(cores)

def summarize(kind, bs, outputs, routing="balanced", require_traffic=False, protocol=None):
    reports=[json.loads(t.strip().splitlines()[-1]) for t in outputs]
    stats={}
    for b in bs:
        ranks = {int(r):v for part in reports for r,v in part[str(b)].items()}
        assert sorted(ranks)==list(range(len(hosts)*8))
        if kind=="timer":
            if protocol is not None:
                assert {v["timer_protocol"] for v in ranks.values()} == {protocol}, "Mismatched timer protocol"
            slow=max(ranks.values(),key=lambda v:v["span_us"])
            stats[b]={key:value for key,value in slow.items() if key not in ('aligned','traffic')}
            if "tail_routes" in slow:
                stats[b]["tail_routes"] = {rank: v["tail_routes"] for rank, v in ranks.items()}
            world=len(ranks)
            assert len({v['aligned']['reference'] for v in ranks.values()})==1
            mte_rows=sum(v['rows'].get('AIV_COMBINE_BLOCK',0) for v in ranks.values())
            dispatch_rows=sum(v['rows'].get('AIV_DISPATCH_BLOCK',0) for v in ranks.values())
            starts = []
            if require_traffic or any('traffic' in v for v in ranks.values()):
                payload_bytes = 0
                for rank, v in ranks.items():
                    traffic = v['traffic']
                    assert traffic['rank'] == rank and traffic['routing'] == routing
                    rows, local = traffic['total_rows'], traffic['self_rows']
                    assert 0 <= local <= rows == v['rows'].get('AIV_DISPATCH_BLOCK', 0)
                    assert traffic['row_bytes'] == 2 * 5120
                    payload_bytes += (rows - local) * traffic['row_bytes']
                    if rows:
                        assert v['aligned']['first_send'] is not None
                        starts.append(v['aligned']['first_send'])
                source = 'expert_recv_count'
            elif routing == 'balanced' and dispatch_rows == world * b * 6 and b * 6 % world == 0:
                # Compatibility with earlier balanced captures that predate the per-rank counts.
                payload_bytes = world * (b * 6 - b * 6 // world) * 10240
                starts = [v['aligned']['first_send'] for v in ranks.values()]
                assert all(t is not None for t in starts)
                source = 'balanced_route_ids'
            if starts:
                first=min(starts)
                last=max(v['aligned']['kernel_end'] for v in ranks.values())
                assert last>first and 0<=mte_rows<=dispatch_rows
                marks={}
                for v in ranks.values():
                    for name,cycle in v['aligned']['last'].items():
                        marks[name]=max(marks.get(name,cycle),cycle)
                stats[b]['fleet']={'payload_rows':dispatch_rows,'mte_rows':mte_rows,
                                   'first_send_to_kernel_end_us':round((last-first)/1000,3),
                                   'nonself_payload_bytes':payload_bytes,'byte_count_source':source,
                                   'nonself_payload_GBs_per_rank':round(payload_bytes/world/(last-first),3),
                                   'last_end_us_from_first_send':{k:round((v-first)/1000,3) for k,v in marks.items()}}
        else:
            assert len({ref for _,ref in ranks.values()})==1
            maxima=sorted(max(it) for it in zip(*(samples for samples,_ in ranks.values())))
            stats[b]={"p50":round(statistics.median(maxima),3),"p95":round(maxima[27]*0.45+maxima[28]*0.55,3)}
    return stats

def recover():
    for case in cfg["recover"]:
        state = json.loads((root/case["run"]/"state.json").read_text(encoding="utf-8"))
        assert state["candidate"]==case.get("run_revision",case["revision"])
        if "source_run" in case:
            source_state=json.loads((root/case["source_run"]/"state.json").read_text(encoding="utf-8"))
            assert source_state["candidate"]==case["revision"]
        folder = "/tmp/dg-"+case["run"]+"/"+case["tag"]
        bs=case["bs"]
        if case.get("available_only"):
            probe = """from pathlib import Path
import re,sys,json
folder=Path(sys.argv[1])
found={}
for batch in map(int,sys.argv[2:]):
    files=list(folder.glob(f'case*_bs{batch}_shared1/rank*_timer.json*'))
    found[batch]=len({f.name.split('_')[0] for f in files if f.stat().st_size})
print(json.dumps(found))"""
            cmd=shlex.join([cfg["python"],"-c",probe,folder,*map(str,bs)])
            counts=[json.loads(v.strip().splitlines()[-1]) for v in checked("inventory",many(lambda i:run_node(i,docker(cmd),45)))]
            bs=[b for b in bs if all(c.get(str(b))==8 for c in counts)]
            if not bs:
                st["timer"][case.get("label",case["revision"])]={}
                continue
        def collect(i):
            cmd=shlex.join([cfg["python"],"-c",COLLECT,folder,case["kind"],str(i),*map(str,bs)])
            return run_node(i,docker(cmd),180)
        outputs=checked("read-"+case["tag"],many(collect))
        key = "latency_us" if case["kind"]=="latency" else "timer"
        st[key][case.get("label",case["revision"])]=summarize(case["kind"],bs,outputs,case.get("routing","balanced"))
    result = {"ranks_per_completed_case":len(hosts)*8,"latency_us":st["latency_us"],"timer":st["timer"]}
    if "observe" in cfg:
        observed = json.loads((root/cfg["observe"]/"state.json").read_text(encoding="utf-8"))
        result["comparison"]={key:observed.get(key) for key in ("stage","detail","latency_us","correctness")}
        result["comparison"]["timer"]={k:v for k,v in observed["timer"].items() if k in cfg.get("include_timers",("row20","historical-native-mte"))}
    record("complete")
    print(json.dumps(result,ensure_ascii=True))

BUILD = r"""set -e
target_dir=$1
source_dir=$2
py=$3
env_file=$4
shift 4
mkdir -p "$target_dir"
cd "$target_dir"
tar --no-same-owner --strip-components=1 -xzf -
for dep in deep-jit magic_enum; do
    test -d "$source_dir/third-party/$dep/include"
    mkdir -p "third-party/$dep"
    cp -a "$source_dir/third-party/$dep/include" "third-party/$dep/"
done
source "$env_file" >/dev/null
export PATH="$(dirname "$py"):$PATH" MAX_JOBS=4 DG_USE_LOCAL_VERSION=0
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
export CXX="$toolchain-g++" CC="$toolchain-gcc"
export CPATH="${CPATH:+$CPATH:}/usr/include"
stdlib=$("$CXX" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):${LD_LIBRARY_PATH:-}"
"$CXX" -std=c++20 -E -x c++ - >/dev/null <<< '#include <format>'
for src in "$target_dir" "$@"; do
    cd "$src"
    ("$py" setup.py build_ext --inplace && PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" "$py" -c 'from pathlib import Path; import deep_gemm; assert Path(deep_gemm._C.__file__).resolve().parent == Path.cwd()/"deep_gemm"') > "$src/build-r2.log" 2>&1 || { rc=$?; awk '/fatal error:|: error:|undefined reference|cannot find|No space|[Kk]illed|ModuleNotFound|RuntimeError:/{if(n++<5)print substr($0,1,320)}' "$src/build-r2.log"; exit "$rc"; }
done
"""

def build_source(label, revision, digest, checkout):
    record(label + "-source", revision)
    archive = job / (label + ".tar.gz")
    owner = cfg.get("archive_owner", "sixer567")
    url = f"https://codeload.github.com/{owner}/DeepGEMM-Ascend-public/tar.gz/{revision}"
    subprocess.run(["curl.exe", "--fail", "--location", "--silent", "--show-error", "--insecure", "--proxy-insecure",
                    "--retry", "2", "--connect-timeout", "12", "--max-time", "120", "-o", str(archive), url],
                   check=True, capture_output=True, timeout=390)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == digest
    incoming = remote + "-" + label + ".tar.gz"
    with client.open_sftp() as sftp:
        sftp.put(str(archive), incoming)
    record("build-" + label, revision)
    deps = "/tmp/dg-" + old
    script = shlex.join(["bash", "-c", BUILD, "build", checkout, deps, cfg["python"], cfg["cann"]])
    checked("build-" + label, many(lambda i: run_node(i, docker(script, True), 2400, incoming)))
    record(label + "-built", revision)

def prepare():
    if "candidate_archive_sha256" in cfg:
        previous = json.loads((root / cfg.get("reference_run", cfg["after_run"]) / "state.json").read_text(encoding="utf-8"))
        assert previous["base"] == base and previous["candidate"] == cfg["source_revision"]
        if "control_build" in cfg:
            control = cfg["control_build"]
            st["control_revision"] = control["revision"]
            build_source("control", control["revision"], control["archive_sha256"], remote + "-control-src")
        if "simd_parent_build" in cfg:
            parent = cfg["simd_parent_build"]
            build_source("simd-parent", parent["revision"], parent["archive_sha256"], remote + "-simd-parent-src")
        build_source("candidate", candidate, cfg["candidate_archive_sha256"], source)
        return
    if "built_run" in cfg:
        previous = json.loads((root / cfg["built_run"] / "state.json").read_text(encoding="utf-8"))
        assert (previous["base"], previous["candidate"], previous["stage"]) == (base, candidate, cfg.get("built_stage","failed:probe"))
        record("reusing-build", cfg["built_run"])
        return
    record("base-source")
    archive=baseline_archive()
    incoming = remote+"-base.tar.gz"
    with client.open_sftp() as sftp:
        sftp.put(str(archive), incoming)
    record("build")
    script = shlex.join(["bash","-c",BUILD,"build",remote+"/base",source,cfg["python"],cfg["cann"],source])
    checked("build",many(lambda i: run_node(i,docker(script,True),2400,incoming)))

SMOKE = r"""import ctypes
import json
import os

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

import deep_gemm
from deep_gemm.testing.envs import init_dist

def run(local):
    rank, world, group = init_dist(local, 8)
    name = group._get_backend(torch.device("npu")).get_hccl_comm_name(rank)
    size, _ = deep_gemm._C.get_symm_buffer_size_for_mega_moe(world,384,1024,6,5120,2304,"fp8xfp4","swiglu",1)
    try:
        handle = deep_gemm._C.SymmBuffer(rank,world,name,size)
    except RuntimeError:
        try:
            acl=ctypes.CDLL("libascendcl.so")
            recent=acl.aclGetRecentErrMsg
            recent.restype=ctypes.c_char_p
            note=(recent() or b"").decode(errors="replace")
            print(json.dumps({"channel_failure_rank":rank,"pid":os.getpid(),"memory_bytes":size,"recent":note[:2400]}),flush=True)
        finally:
            raise
    dist.barrier(group)
    print(json.dumps({"channel_ok_rank":rank,"memory_bytes":size}),flush=True)
    del handle
    dist.destroy_process_group()

if __name__ == "__main__":
    mp.spawn(run,nprocs=8,join=True)
"""


def check_channels():
    wait_free("baseline-ubmem")
    output = run_output + "/ubmem"
    record("running:baseline-ubmem", {"ports":cfg["hccl_npu_ports"]})
    def check(i):
        env = f"export MASTER_ADDR={q(hosts[0])} MASTER_PORT={int(cfg['master_port'])} WORLD_SIZE={len(hosts)} RANK={i}"
        cmd = "\n".join(["set -e","cd "+q(baseline_source),runtime_env,env,"mkdir -p "+q(output),
                          "cat > "+q(output+"/check.py")+" <<'PY_EP64_CHECK'",SMOKE,"PY_EP64_CHECK",
                          "timeout -k 15 210 "+shlex.join([cfg["python"],output+"/check.py"])+" >"+q(output+"/worker.log")+" 2>&1 || { rc=$?; tail -45 "+q(output+"/worker.log")+"; exit \"$rc\"; }",
                          "grep -F "+q('"channel_ok_rank"')+" "+q(output+"/worker.log")])
        return run_node(i,docker(cmd),240)
    rows = checked("baseline-ubmem", many(check))
    ranks = sorted(int(r) for text in rows for r in re.findall(r'"channel_ok_rank":\s*(\d+)',text))
    assert ranks == list(range(len(hosts)*8)), "incomplete UBMEM rank set"
    st["ubmem_smoke"]={"ranks":len(ranks),"hccl_npu_socket_port_range":cfg["hccl_npu_ports"]}
    record("baseline-ubmem-ok")

def sweep():
    if cfg.get("previous_evidence"):
        prior=json.loads((root/cfg["previous_evidence"]/"state.json").read_text(encoding="utf-8"))
        st["previous"]={k:prior.get(k) for k in ("candidate","stage","failures","latency_us","correctness")}
        if cfg.get("previous_worker"):
            prior_log = "/tmp/dg-" + cfg["previous_evidence"] + "/" + cfg["previous_worker"] + "/worker.log"
            cmd = shlex.join([cfg["python"], "-c", WORKER_PHASE, prior_log])
            rows = many(lambda i: run_node(i, docker(cmd), 30))
            st["previous"]["workers"] = [
                json.loads(out.strip().splitlines()[-1].removeprefix("worker_phase=")) if rc == 0 else {"probe_rc": rc}
                for rc, out in rows]
    prepare()
    if "after_run" in cfg:
        record("waiting-for-prior-sweep", cfg["after_run"])
        prior_state = root / cfg["after_run"] / "state.json"
        while True:
            prior = json.loads(prior_state.read_text(encoding="utf-8"))
            done = prior["stage"] in cfg["after_terminal"] if "after_terminal" in cfg else prior["stage"] == "complete" or prior["stage"].startswith("failed:")
            if done:
                break
            time.sleep(5)
    elif "hccl_npu_ports" in cfg:
        check_channels()
    if "paired_routes" in cfg:
        cfg["comparison"] = [dict(case, kind=kind) for kind in ("latency", "timer") for case in cfg["paired_routes"]]
    if "comparison" in cfg:
        st["failures"] = {}
        for case in cfg["comparison"]:
            if (cfg.get("check_before_timing") and case["kind"] == "timer"
                    and "failed:latency-" + case["label"] in st["failures"]):
                continue
            try:
                sample(case["kind"], case["route"], case.get("bs", tokens), case["label"], case.get("checkout"), case.get("cache"), case.get("kernel_sha256"), case.get("routing","balanced"))
            except RuntimeError:
                if not st["stage"].startswith("failed:"):
                    raise
                st["failures"][st["stage"]] = st["detail"]
                if st["stage"] in cfg.get("stop_after_failed_cases", ()):
                    break
                if cfg.get("stop_on_error"):
                    raise
                record("case-recorded")
        record("failed:comparison" if st["failures"] else "complete", list(st["failures"]))
        print(json.dumps({"candidate":candidate,"base":base,"stage":st["stage"],"latency_us":st["latency_us"],
                          "timer_available":list(st["timer"]),"correctness":st["correctness"],
                          "phase_windows":st["timer"] if cfg.get("return_windows") else {},
                          "failed_cases":list(st["failures"]),"archive":str(job)}))
        if st["failures"]:
            raise SystemExit(1)
        return
    sample("latency",None,tokens)
    for pct in ratios:
        sample("latency",pct,tokens)
    values=st["latency_us"]
    slower={p:[b for b in tokens if values["mte"+str(p)][b]["p50"]>values["upstream"][b]["p50"]] for p in ratios}
    paired=sorted(set(b for batches in slower.values() for b in batches))
    if paired:
        sample("timer",None,paired)
        for p,bs in slower.items():
            if bs: sample("timer",p,bs)
    for pct in ratios:
        sample("check",pct,tokens)
    record("complete")
    print(json.dumps({k: st[k] for k in ("candidate","base","stage","latency_us","correctness")} |
                     {"timer_available":list(st["timer"]), "archive":str(job)}, ensure_ascii=True))

runtime_env = "\n".join([
    "source "+q(cfg["cann"])+" >/dev/null",
    'toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu-g++"',
    'stdlib=$("$toolchain" -print-file-name=libstdc++.so.6)',
    'export LD_LIBRARY_PATH="$(dirname "$stdlib"):${LD_LIBRARY_PATH:-}"',
    "export PATH="+q(str(PurePosixPath(cfg["python"]).parent))+':"$PATH" PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" DG_USE_LOCAL_VERSION=0',
])
if "hccl_npu_ports" in cfg:
    runtime_env += "\nexport HCCL_NPU_SOCKET_PORT_RANGE="+q(cfg["hccl_npu_ports"])

if __name__ == "__main__":
    client=connect()
    try:
        if "recover" in cfg:
            recover()
        else:
            sweep()
    except Exception as exc:
        if not st.get("stage","").startswith("failed:"):
            record("failed:"+st.get("stage","start"), {"error":type(exc).__name__,"message":str(exc)[:300]})
        raise
    finally:
        client.close()
