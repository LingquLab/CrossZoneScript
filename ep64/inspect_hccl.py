"""Read the failed local-rank process on each node and return genuine error records."""
import json
import shlex

import resume as job

PROBE = r'''
import json, os, re, socket, sys
from collections import Counter
from pathlib import Path

case=Path(sys.argv[1]); node=int(sys.argv[2])
worker=case/"worker.log"
last=worker.stat().st_mtime
with worker.open("rb") as f:
    f.seek(max(0,worker.stat().st_size-512*1024))
    log=f.read().decode(errors="replace")
match=re.search(r"-- Process (\d+) terminated with the following error:",log)
local=int(match[1]) if match else None
group_rank=node*8+local if local is not None else None
rank_tag=f"userRank[{group_rank}]"
roots=[Path.home()/"ascend/log",Path("/var/log/npu/slog")]
if os.environ.get("ASCEND_PROCESS_LOG_PATH"): roots.insert(0,Path(os.environ["ASCEND_PROCESS_LOG_PATH"]))
paths={f for root in roots for sub in ("debug/plog","run/plog","plog") for f in (root/sub).glob("plog*")
       if f.is_file() and last-360<=f.stat().st_mtime<=last+45}

def read(path):
    with path.open("rb") as f:
        f.seek(max(0,path.stat().st_size-6*1024*1024))
        return f.read().decode(errors="replace").splitlines()

def clean(line):
    if re.search(r"password|passwd|credential|private.key|authorization:|://[^/ ]+@",line,re.I): return ""
    line=re.sub(r"0x[0-9a-f]{9,}","0x...",line,flags=re.I)
    return line.strip()[:440]

files=[]; worker_pids=set()
for path in sorted(paths,key=lambda p:abs(p.stat().st_mtime-last)):
    lines=read(path)
    if not any(rank_tag in line and "userRankSize[64]" in line for line in lines): continue
    m=re.search(r"plog[-_](\d+)",path.name)
    if m: worker_pids.add(m[1])
    files.append((path,lines))
if worker_pids:
    already={p for p,_ in files}
    for path in sorted(paths-already):
        if any(re.search(r"plog[-_]"+pid+r"[_\-.]",path.name) for pid in worker_pids):
            files.append((path,read(path)))
severity=re.compile(r"^\s*\[(ERROR|FATAL|ERR|WARN(?:ING)?)\]",re.I)
bad_warn=re.compile(r"\bfailed\b|\berrno\b|\bnot supported\b|\bcan(?:not|'t)\b|\bdenied\b|\brefused\b|\bret\[(?!0\])",re.I)
key=re.compile(r"\bHCCL\b|\bHCOMM\b|\bDRV\b|\bRUNTIME\b|\bASCENDCL\b|\bDEVMM\b|ChannelAcquire|U[Bb][Mm]em|IpcMem|endpoint|ra_ub|HDC",re.I)
counts=Counter(); rows=[]
for path,lines in files:
    init=next((n for n,v in enumerate(lines) if "InitCollComm" in v and rank_tag in v),0)
    for n,line in enumerate(lines):
        sev=severity.search(line)
        if not sev: continue
        if sev[1].upper().startswith("WARN") and not bad_warn.search(line): continue
        counts[sev[1]]+=1
        if n>=init and key.search(line):
            v=clean(line)
            if v: rows.append((path.name,n,v))
rows.sort(key=lambda item: (re.search(r"\d{4}-\d{2}-\d{2}-\d{2}:\d{2}:\d{2}\.\d+",item[2]) or [""])[0])
unique=[]; seen=set()
for name,n,v in rows:
    signature=re.sub(r"^.*?(?=\[[\w./-]+\.(?:cc|cpp|c|h):\d+\])","",v)
    if signature not in seen:
        seen.add(signature);unique.append(v)
acq=[]
if not unique:
    for path,lines in files:
        matches=[clean(v) for v in lines if re.search(r"HcclChannelAcquire|ChannelMgr|ChannelManager|AllocChannel|CreateChannel|Transport.*Error|HcommChannel",v,re.I)]
        acq.extend(v for v in matches[-3:] if v)
print(json.dumps({"node":node,"rank":group_rank,"pids":sorted(worker_pids),"files":[p.name for p,l in files],
    "levels":dict(counts),"first_errors":unique[:6],"last_errors":unique[-2:] if len(unique)>6 else [],
    "channel_records":acq[:3],"pmu_files":len(list(case.glob("case*/rank*_msprof.csv")))},ensure_ascii=True))
'''

def node_diagnostic(i):
    case=job.remote+"/latency-upstream"
    cmd=shlex.join([job.cfg["python"],"-c",PROBE,case,str(i)])
    return job.run_node(i,job.docker(cmd),75)

job.client=job.connect()
try:
    rows=job.many(node_diagnostic)
    reports=[json.loads(out.strip().splitlines()[-1]) if rc==0 else {"node":i,"probe_rc":rc} for i,(rc,out) in enumerate(rows)]
    print(json.dumps(reports,ensure_ascii=True))
    if any(rc for rc,_ in rows): raise SystemExit(2)
finally:
    job.client.close()
