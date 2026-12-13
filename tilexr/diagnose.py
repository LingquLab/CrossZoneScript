"""Inspect an existing batch attempt without touching the devices."""
import json
import re
from build import SESSION
from connection import connect, execute, inputs

INSPECT = r'''import collections, json, re, sys
from pathlib import Path
root=Path(sys.argv[1])
attempt=root/sys.argv[2]
by_reason={}
def inspect(path, rank):
    with path.open("rb") as stream:
        stream.seek(max(0,path.stat().st_size-64000))
        lines=stream.read().decode("utf8","replace").splitlines()
    completed={}
    for line in lines:
        if "correctness=pass" in line:
            cid=re.search(r"\bcase_id=(\S+)",line)
            step=re.search(r"\bround=(\d+)",line)
            if cid and step: completed[cid[1]]=max(completed.get(cid[1],-1),int(step[1]))
    matched=[s for s in lines if re.search(r"error|fail|timed? ?out|not ready|requires|kill|exception|mismatch|aborted|assert|insufficient|bad_alloc|cannot|rc=|ret=",s,re.I) and "Traceback (" not in s]
    if not matched and not completed:
        matched=lines[-3:]
    for line in matched[-5:]:
        line=line.strip()
        if len(line)>420 or not line or 'correctness=pass' in line or re.search(r'password|authorization:|token=|secret',line,re.I): continue
        line=re.sub(r'0x[0-9a-fA-F]{6,}', '<addr>',line)
        by_reason.setdefault(line[:200],set()).add(rank)
    return completed
logs=list((attempt/'bench'/'batch').glob('server-*-rank-*.log'))
results={}
for path in sorted(logs):
    rank=int(re.search(r'rank-(\d+)',path.name)[1])
    results[rank]=inspect(path,rank)
inspect(attempt/'launcher.log',-1)
state=json.loads((root/'scheduler.json').read_text()) if (root/'scheduler.json').is_file() else {}
print('T7 '+json.dumps({'rank_logs':len(logs),'max_round_in_log_tail':results,'passed':len(state.get('passed',[])),'active':state.get('active'),'reasons':[{'text':k,'ranks':sorted(v)} for k,v in by_reason.items()][:20]}))'''


def main():
    args,nodes=inputs()
    rel=args["attempt"]
    if not re.fullmatch(r"batch-\d{3}-T[1-9][ab]?/attempt-\d{3}",rel):
        raise ValueError("expected a case batch attempt")
    base=json.loads((SESSION/"build.json").read_text())["base"]
    with connect(args) as jump:
        rows=execute(jump,nodes[0],["python3","-",base+"/results",rel],data=INSPECT.encode(),timeout=30)
    if len(rows)!=1: raise RuntimeError("missing diagnostic result")
    print(rows[0])


if __name__=="__main__":
    main()
