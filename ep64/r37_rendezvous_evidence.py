"""Correlate the failed R37 rendezvous with its worker, plog and host lifecycle records."""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path


SIGNALS = {
    "c10d_peer_reset": r"connection reset by peer",
    "store_get_id": r"retrieving hcclUniqueId|store->get\('0'\)",
    "bind_in_use": r"address already in use|EADDRINUSE",
    "refused": r"connection refused|ECONNREFUSED",
    "communication_timeout": r"timed out|connection timeout|connect timeout",
    "HCOMM_internal": r"HCOMM_CHANNEL_STATUS_FAILED_INTERNAL",
    "hccl_api_failure": r"Hccl\w+.{0,140}(?:failed|error code)",
    "device_error": r"AICORE_ERROR|aivec error|device-side assert|vector core exception",
    "disk_full": r"No space left on device|ENOSPC",
    "plog_open_warning": r"can not open file.{0,160}/plog/",
    "oom": r"out of memory|oom.kill|Cannot allocate memory",
    "spawn_peer_cleanup": r"Terminating process \d+ via signal",
    "received_signal": r"received (?:fatal )?signal|terminated with signal|SignalException",
    "worker_case": r"\[\s*\d+/\d+\]\s*H/I=",
}


def flags(line):
    return [k for k, pattern in SIGNALS.items() if re.search(pattern, line, re.I)]


def tail(path, limit):
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - limit))
        return f.read(limit).decode(errors="replace")


def query(args, timeout=15):
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        return p.returncode, p.stdout.decode(errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return type(exc).__name__, ""


def inspect_worker(folder, node):
    log = folder / "worker.log"
    if not log.is_file():
        return {"log_exists": False}
    text = tail(log, 512 * 1024)
    rc, birth = query(["stat", "-c", "%W", "--", str(log)])
    info = dict(log_exists=True, log_bytes=log.stat().st_size, mtime=log.stat().st_mtime,
                birth=int(birth) if rc == 0 and birth.strip().isdigit() and int(birth) else None,
                flags=flags(text), case_entered=bool(re.search(SIGNALS["worker_case"],text)))
    if node not in (0, 1):
        return info
    pids = set(re.findall(r"plog-(\d+)[_.-]|(?:\bPID[:= ]+|Terminating process )(\d+)|\b[A-Z]+\((\d+),", text))
    pids = sorted({int(pid) for match in pids for pid in match if pid})[:24]
    roots = [Path.home()/"ascend/log", Path("/var/log/npu/slog")]
    if os.getenv("ASCEND_PROCESS_LOG_PATH"):
        roots.append(Path(os.environ["ASCEND_PROCESS_LOG_PATH"]))
    paths = set()
    for root in roots:
        for sub in ("run/plog","debug/plog","plog",""):
            for pid in pids:
                for path in (root/sub).glob(f"plog-{pid}*"):
                    if (re.match(rf"plog-{pid}(?:\D|$)", path.name) and path.is_file()
                            and abs(path.stat().st_mtime-info["mtime"]) < 300):
                        paths.add(path)
    rows = []
    for path in sorted(paths):
        for line in tail(path, 256*1024).splitlines():
            if not re.search(r"\[(?:ERROR|FATAL)\]|\b(?:EE|EI|EJ)\d{4}\b",line):
                continue
            stamp = re.search(r"\b(\d{4}-\d\d-\d\d)[ T-](\d\d:\d\d:\d\d)(?:[.,](\d{1,6}))?", line)
            when = None
            if stamp:
                when = datetime.fromisoformat(stamp[1]+"T"+stamp[2]+"."+(stamp[3] or "0")).timestamp()
                if abs(when-info["mtime"]) > 300:
                    continue
            codes = re.findall(r"\b(?:EE|EI|EJ)\d{4}\b|(?:errCode|retCode|error code)\s*[=: ]+\s*(?:0x[\da-fA-F]+|\d{1,10})", line, re.I)
            components = re.findall(r"\b(?:HCCL|HCOMM|TDT|RUNTIME|DRV|GE|ACL|AICPU)\b",line, re.I)
            functions = re.findall(r"\b(?:Hccl|Hcomm|aclrt|rtSet|rtGet|rtCtx|rtDevice)[a-zA-Z0-9_]+",line)
            row = dict(time=when, pid=int(re.search(r"plog-(\d+)",path.name)[1]), flags=flags(line),
                       codes=codes[:3], functions=functions[:2], components=components[:2])
            rows.append(row)
    info.update(worker_pids=pids, matched_plogs=len(paths), error_records=len(rows),
                first_errors=sorted(rows,key=lambda r:(r["time"] is None,r["time"] or 0))[:8])
    return info


def host_records(container, folder, start, end, pids):
    assert 0 < end-start <= 2700
    rc, records = query(["docker","events","--since",str(start),"--until",str(end),"--filter","type=container",
                         "--filter","container="+container,"--format","{{json .}}"], 25)
    events = []
    associated = set()
    retained = 0
    for line in records.splitlines():
        ev = json.loads(line)
        action, _, cmd = ev.get("Action","").partition(": ")
        attr = ev.get("Actor",{}).get("Attributes",{})
        exec_id = attr.get("execID")
        retained += 1
        own = folder in cmd and "timeout -k 18 2100" in cmd
        if own and exec_id:
            associated.add(exec_id)
        if action in ("kill","die","oom","stop","restart","start","pause","unpause"):
            events.append(dict(action=action, signal=attr.get("signal"), exit=attr.get("exitCode"), time=ev.get("timeNano")))
        elif own or (exec_id and exec_id in associated and action=="exec_die"):
            events.append(dict(action=action, subject="worker_exec", exit=attr.get("exitCode"), time=ev.get("timeNano")))
        elif action=="exec_start" and re.search(r"(?:^|[;&|/\s])(?:pkill|killall|kill)\s",cmd):
            targets = [p for p in pids if re.search(rf"(?<!\d){p}(?!\d)",cmd)]
            if targets or re.search(r"ep64_traffic_|test_mega_moe|dg-native-submit-stages|(?:pkill|killall)[^;&|]{0,60}\bpython",cmd):
                events.append(dict(action=action, subject="signal_command_matching_pid_or_name",
                                   pid_matches=targets, time=ev.get("timeNano")))
    result = dict(window_epoch=[start,end],docker_query_rc=rc, docker_records_in_window=retained, events=events[:24])
    rc, inspect = query(["docker","inspect","--format","{{.Id}} {{.HostConfig.PidMode}}",container])
    if rc or not re.fullmatch(r"[0-9a-f]{64}", (inspect.split() or [""])[0]):
        result["inspect_rc"] = rc
        return result
    ident, *pid_mode = inspect.split()
    result["host_pid_namespace"] = pid_mode == ["host"]
    # Kernel victim PIDs can be joined to container PIDs only in a shared PID namespace.
    journal_rc, output = query(["journalctl","-k","--no-pager","--since","@"+str(start),"--until","@"+str(end),
                                "--grep","(?i)out of memory|oom-kill|killed process|memory cgroup out of memory",
                                "-n","200","-o","short-unix"])
    result["kernel_oom_query_rc"] = journal_rc
    victims = []
    for line in output.splitlines():
        target = re.search(r"\bKilled process (\d+)|\bpid=(\d+)", line, re.I)
        pid = int(next(v for v in target.groups() if v)) if target else None
        if ident[:12] in line or (result["host_pid_namespace"] and pid in pids):
            victims.append(dict(epoch=line.split()[0],pid=pid,container_id_matched=ident[:12] in line,
                                worker_pid_matched=result["host_pid_namespace"] and pid in pids))
    result["kernel_oom_matches"] = victims[:10]
    return result


def collect(directory):
    import native_submit_stages as stages
    from r37_shm_retry import RUN as original
    from r37_worker_evidence import error_details
    from native_saved_tail import read
    from r33_failed_workers import sample_log
    source = directory.parents[2]/"ep64-r37-bs128-fused-submit-trace"/"1/execution"
    run = original+"-fused-trace"
    manifest = source/(run+".json")
    plan = read(manifest)
    assert read(source/"execution.json")["status"]=="EXITED"
    assert (plan["run"],plan["candidate"],plan["base"])==(run,stages.SHA,stages.tail.BASE)
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    state = read(resume.job/"state.json")
    tag = "timer-"+stages.LABEL
    assert state["stage"]=="failed:comparison" and state["candidate"]==stages.SHA
    workers = state["failures"]["failed:"+tag]
    program = Path(__file__).read_text(encoding="utf-8")
    def inspect_node(w):
        node = w["node"]
        log = resume.job/(tag+"-"+str(node)+".log")
        saved = sample_log(log)
        result = dict(rc=w["rc"], phase=saved.get("phase",{}))
        if node in (0,1):
            result["launcher_error"]=error_details(log)
            text = tail(log, 65536) if log.is_file() else ""
            result["recorded_event_query_rc"]=re.findall(r"^container_event_query_rc=(\d+)", text,re.M)
            result["recorded_lifecycle_events"]=re.findall(r"^container_event=(kill|stop|die|oom|restart) signal=([0-9A-Z]*) exit=(\d*)",text,re.M)[:10]
        folder = resume.node_output(node)+"/"+tag
        cmd = shlex.join([plan["python"],"-I","-B","-c",program,"--worker",folder,"--node",str(node)])
        rc,raw = resume.run_node(node,resume.docker(cmd),90)
        result["worker_read_rc"] = rc
        if rc:
            return result
        worker = json.loads(raw.splitlines()[-1])
        result["worker"] = worker
        if node in (0,1) and worker.get("log_exists"):
            seconds = int(result["phase"].get("seconds",0))
            span = min(max(seconds,30),2200)
            anchor = int(worker["mtime"])
            birth = worker.get("birth")
            if birth and anchor-span-30 <= birth <= anchor:
                start,end = birth-10, max(birth+span,anchor)+20
                result["window_source"]="worker_birth_and_phase"
            else:
                start,end = anchor-span-10, anchor+span+20
                result["window_source"]="last_write_plus_minus_phase"
                if end-start > 2700:
                    start,end = int(state["time"])-span-30, int(state["time"])+15
                    result["window_source"]="controller_finish_and_phase"
            host_cmd = shlex.join(["python3","-I","-B","-c",program,"--host",plan["container"],
                                   "--folder",folder,"--window",str(start),str(end),"--pids",json.dumps(worker["worker_pids"])])
            rc,raw = resume.run_node(node,host_cmd,70)
            result["host_read_rc"] = rc
            if not rc:
                result["host"] = json.loads(raw.splitlines()[-1])
        return result
    with resume.connect() as resume.client:
        records = {w["node"]:inspect_node(w) for w in workers}
    return dict(run=run,candidate=stages.SHA,master_node=0,master_port=plan["master_port"],
                worker_timeout_s=2100, worker_shell_observer=bool(plan.get("observe_worker_termination")),nodes=records)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--args-file",type=Path)
    parser.add_argument("--worker",type=Path)
    parser.add_argument("--node",type=int)
    parser.add_argument("--host")
    parser.add_argument("--folder")
    parser.add_argument("--window",type=int,nargs=2)
    parser.add_argument("--pids")
    args=parser.parse_args()
    if args.worker:
        answer=inspect_worker(args.worker,args.node)
    elif args.host:
        answer=host_records(args.host,args.folder,*args.window,json.loads(args.pids))
    else:
        answer=collect(args.args_file.parent)
    print(json.dumps(answer,separators=(",",":")))
