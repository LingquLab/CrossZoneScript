"""Read the terminal T7 messages and process-scoped CANN evidence for this attempt."""
from concurrent.futures import ThreadPoolExecutor
import json
import shlex
from connection import connect, execute, inputs
from profile_run import ROOT

READ = r"""
import json, pathlib, re, subprocess, sys
root=pathlib.Path(sys.argv[1])
part=sys.argv[2]
stage=root/"results/T7-2-dedicated-final24/performance"
def tail(path, limit=65536):
    with path.open("rb") as f:
        f.seek(max(0,path.stat().st_size-limit))
        return f.read(limit).decode(errors="replace")
def clean(s):
    s=re.sub(r"^\[[0-9-]+ [0-9:.]+\]\s*", "", s.strip())
    if not s or re.search(r"(?i)password|secret|token\s*[=:]\s*\S+|authorization:",s): return ""
    if s.startswith(("Traceback (","File \"","raise ","return ")): return ""
    return s[:260]
if part=="jump":
    files=[stage/"launcher.log",*sorted(stage.glob("node-*.log"))]
else:
    files=sorted(stage.glob("rank-*/stdout.log"))
out={"logs":len(files),"empty":0,"bytes":[],"terminal":[]}
seen=set()
for f in files:
    if not f.is_file(): continue
    size=f.stat().st_size
    out["bytes"].append(size)
    if not size: out["empty"]+=1; continue
    cols=[s for line in tail(f).splitlines() if (s:=clean(line))]
    # A plain C++ exception (e.g. operation name + integer) may lack ERROR in the text.
    for s in cols[-3:][::-1]:
        if s not in seen and len(out["terminal"])<8:
            out["terminal"].append([f.parent.name if part!="jump" else f.name,s])
            seen.add(s)
if part=="node" and files:
    mt=max(p.stat().st_mtime for p in files)
    home=pathlib.Path.home()
    cands=[]
    for parent in (home/"ascend/log/debug/plog",home/"ascend/log/run/plog",home/"ascend/log/plog",
                   pathlib.Path("/var/log/npu/slog/host-0")):
        if parent.is_dir():
            cands.extend(p for p in parent.glob("*") if p.is_file() and abs(p.stat().st_mtime-mt)<=120)
    hits=[]
    for path in sorted(cands,key=lambda p:abs(p.stat().st_mtime-mt))[:30]:
        data=tail(path,131072)
        if not re.search(r"tilexr_combine_ht_test",data,re.I): continue
        for line in data.splitlines():
            if re.search(r"(?i)\[error\]|RaInit.*(failed|328002)|kernel.*exception|TileXRClock.*(?:fail|timeout)",line):
                s=clean(line)
                if s and s not in hits: hits.append(s)
        if len(hits)>=5: break
    out["plog_candidates"]=len(cands)
    out["plog_task_errors"]=hits[:5]
    cmd=["journalctl","-q","-k","--since","@"+str(int(mt)-90),"--until","@"+str(int(mt)+35),"--no-pager","-o","cat"]
    try:
        p=subprocess.run(cmd,capture_output=True,timeout=8)
        kernel=p.stdout.decode(errors="replace")
        out["kernel_task_faults"]=[clean(l) for l in kernel.splitlines() if
              re.search(r"tilexr_combine",l,re.I) and re.search(r"segfault|trap|killed process|out of memory|oom",l,re.I)][:3]
    except (OSError,subprocess.TimeoutExpired):
        pass
print("T7 "+json.dumps(out))
"""
if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        stdin,stdout,_=jump.exec_command(shlex.join(["python3","-",ROOT,"jump"]),timeout=20)
        stdin.write(READ)
        stdin.channel.shutdown_write()
        report={"jump":json.loads(stdout.read().decode().split("T7 ",1)[1])}
        if stdout.channel.recv_exit_status(): raise RuntimeError("controller diagnostic failed")
        def check(node):
            rows=execute(jump,node,["python3","-",ROOT,"node"],data=READ.encode(),timeout=35)
            return node,json.loads(rows[-1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            report["nodes"]=dict(pool.map(check,nodes))
    print(json.dumps(report,separators=(",",":")))
