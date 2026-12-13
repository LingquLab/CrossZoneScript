"""Read signal provenance saved during the R37 shutdown on three representative hosts."""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path


# Node 0's Docker exec exited at 1797141956.791, node 1's at 1797141961.536.
START, END = 1797141948, 1797141964
CALLS = {"kill":"a1", "tkill":"a1", "tgkill":"a2", "pidfd_send_signal":"a1",
         "rt_sigqueueinfo":"a1", "rt_tgsigqueueinfo":"a2"}


def command(argv):
    try:
        p = subprocess.run(argv, capture_output=True, timeout=12, env={**os.environ, "LC_ALL":"C"})
        return p.returncode, p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace")
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired) as exc:
        return type(exc).__name__, "", ""


def safe_name(text):
    text = Path(text).name
    return text if re.fullmatch(r"[a-zA-Z0-9_.@:+-]{1,80}", text) else None


def audit_signals(call, text, markers):
    events = {}
    for line in text.splitlines():
        m = re.search(r"msg=audit\(([\d.]+):(\d+)\)",line)
        if m and START <= float(m[1]) <= END:
            events.setdefault((m[1],m[2]),[]).append(line)
    signals = []
    for (stamp, _), rows in events.items():
        syscall = next((line for line in rows if line.startswith("type=SYSCALL ")), "")
        fields = dict(re.findall(r'\b(\w+)=("[^"]*"|\S+)',syscall))
        if fields.get("success") != "yes" or fields.get(CALLS[call],"").lower().lstrip("0") != "f":
            continue
        evidence = "\n".join(rows)
        for arg in re.findall(r"\bproctitle=([A-Fa-f0-9]{4,8192})\b", evidence):
            if len(arg)%2==0:
                evidence += "\n" + bytes.fromhex(arg).decode(errors="replace").replace("\0"," ")
        matched = [name for name,value in markers.items() if value and value in evidence]
        # Keep node-wide counts separate. Only a task identifier links a sender to the benchmark.
        signals.append(dict(epoch=float(stamp), marker=matched, call=call,
                            sender=safe_name(fields.get("comm","").strip('"')) if matched else None))
    return signals


def inspect_host(container, folder, run):
    rc, ident, _ = command(["docker","inspect","--format","{{.Id}}",container])
    markers = {"run":run, "worker_path":folder}
    if rc == 0 and re.fullmatch(r"[a-f0-9]{64}",ident.strip()):
        markers["container"] = ident.strip()[:12]
    def date_args(t):
        return time.strftime("%m/%d/%Y %H:%M:%S",time.localtime(t)).split()
    audit = {}
    for call in CALLS:
        rc, text, err = command(["ausearch","--input-logs","-ts",*date_args(START),"-te",*date_args(END),
                                 "-sc",call,"--raw"])
        signals = audit_signals(call,text,markers)
        audit[call] = dict(rc=rc, recorded_sigterm=len(signals),
                           scoped=[s for s in signals if s["marker"]][:12])
        if rc:
            if re.search("permission denied|cannot open|error opening|no such file",err,re.I):
                audit[call]["reason"]="unreadable_log_or_config"
            elif "no matches" in (err+text).lower():
                audit[call]["reason"]="no_matching_records"
            elif "unknown syscall" in err.lower():
                audit[call]["reason"]="unsupported_syscall"
        if rc == "FileNotFoundError":
            break
    # Search existing service/kernel messages only in the measured shutdown interval.
    args = ["journalctl","--since","@"+str(START),"--until","@"+str(END),"--no-pager","-o","json"]
    rc, text, err = command(args+["-n","256","--grep","(?i)SIGTERM|signal 15|terminat|preempt|cancel|time limit|out of memory|oom.kill"])
    journal = []
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        row = json.loads(line)
        message = str(row.get("MESSAGE",""))
        evidence = message+" "+str(row.get("_SYSTEMD_CGROUP",""))
        hit = [k for k,v in markers.items() if v in evidence]
        if not hit:
            continue
        kinds = [k for k,pattern in (("signal",r"SIGTERM|signal 15"),("end",r"terminat"),
                 ("preempt",r"preempt"),("cancel",r"cancel"),("time_limit",r"time limit"),
                 ("memory",r"out of memory|oom.kill")) if re.search(pattern,message,re.I)]
        journal.append(dict(epoch_us=row.get("__REALTIME_TIMESTAMP"),unit=safe_name(row.get("_SYSTEMD_UNIT","")),
                            comm=safe_name(row.get("_COMM","")),marker=hit,kinds=kinds))
    available, sample, _ = command(args+["-n","1","--output-fields=_TRANSPORT"])
    return dict(audit=audit, journal_rc=rc, matched_journal=journal[:16],
                journal_coverage_rc=available, any_journal_in_window=any(l.startswith("{") for l in sample.splitlines()))


def worker_notes(path):
    if not path.is_file():
        return {"exists":False}
    items=[]
    # This is the 1470-byte rank-0 node worker log, not a host-wide log.
    for raw in path.read_bytes()[:8192].decode(errors="replace").splitlines():
        if re.search(r"password|credential|secret|bearer\s|authorization|token[=:]|https?://",raw,re.I):
            continue
        if not re.search(r"\bwarning\b|\berror\b|\[W\d{4}|\[E\d{4}|SIG\w+|terminated|exception|c10d|initializing|TCPStore|resource_tracker|leaked semaphore",raw,re.I):
            continue
        clean = re.sub(r"[\x00-\x1f\x7f]"," ",raw)
        clean = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b","<host>",clean)
        items.append(clean[:300])
    return dict(exists=True,notes=items[:8])


def collect(directory):
    import native_submit_stages as stages
    from native_saved_tail import read
    from r37_shm_retry import RUN as original
    run = original+"-fused-trace"
    execution = directory.parents[2]/"ep64-r37-bs128-fused-submit-trace"/"1/execution"
    manifest = execution/(run+".json")
    plan=read(manifest)
    assert read(execution/"execution.json")["status"]=="EXITED"
    assert (plan["run"],plan["candidate"],plan["master_port"])==(run,stages.SHA,39477)
    sys.argv=[sys.argv[0],"--args-file",str(manifest)]
    import resume
    state=read(resume.job/"state.json")
    assert state["stage"]=="failed:comparison" and state["candidate"]==stages.SHA
    source=Path(__file__).read_text(encoding="utf-8")
    nodes={}
    def query(node,exe,args,container=False):
        cmd=shlex.join([exe,"-I","-B","-c",source,*args])
        rc,output=resume.run_node(node,resume.docker(cmd) if container else cmd,120)
        return {"read_rc":rc} if rc else json.loads(output.splitlines()[-1])
    with resume.connect() as resume.client:
        for node in (0,2,1):
            folder=resume.node_output(node)+"/timer-"+stages.LABEL
            nodes[node]=query(node,"python3",["--host",plan["container"],"--folder",folder,"--run",run])
            if node==0:
                nodes[node]["worker_log"]=query(node,plan["python"],["--worker",folder+"/worker.log"],True)
    return dict(run=run,window_epoch=[START,END],nodes=nodes)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--args-file",type=Path)
    p.add_argument("--host")
    p.add_argument("--folder")
    p.add_argument("--run")
    p.add_argument("--worker",type=Path)
    a=p.parse_args()
    if a.worker: result=worker_notes(a.worker)
    elif a.host: result=inspect_host(a.host,a.folder,a.run)
    else: result=collect(a.args_file.parent)
    print(json.dumps(result,separators=(",",":")))
