"""Return bounded diagnostics for the interrupted run without repeating any rank work."""
from concurrent.futures import ThreadPoolExecutor
import json
import shlex
from connection import inputs, connect, execute
from profile_run import ROOT

READER = r"""
import collections, json, pathlib, re, sys
root=pathlib.Path(sys.argv[1])
part=sys.argv[2]
diagnostic=re.compile(r'(?i)returned -\d+|drift_model|requires READY|failed|failure|error|exception|cannot|not found|timeout|invalid|unsupported|mismatch|killed|aborted|does not|no such|not ready|not permitted|permission denied|address already|terminate called|bad alloc|assert|out of memory|no space|unavailable')
def messages(path):
    try:
        with path.open('rb') as f:
            first=f.read(24576)
            f.seek(max(len(first),path.stat().st_size-24576))
            data=(first+b'\n'+f.read(24576)).decode(errors='replace')
    except FileNotFoundError:
        return []
    lines=[]
    for line in data.splitlines():
        if not line.strip() or not diagnostic.search(line) or re.search(r'(?i)password|access.token|authorization:',line):
            continue
        if line.lstrip().startswith(('raise ','if ','except ','File "')):
            continue
        line=' '.join(line.split())
        if line not in lines:
            lines.append(line[:320])
    return lines[:3]+lines[-2:] if len(lines)>5 else lines
cases=root/'results'
kinds=collections.Counter()
for p in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
    try:
        argv=p.read_bytes().split(b'\0')
        for name in ('t7_launch.py','run_jump.py','run.py','tilexr_combine_ht_test'):
            if any(a.endswith(('/'+name).encode()) and str(root).encode() in a for a in argv) or (name.encode() in argv and (p.parent/'cwd').resolve()==root):
                kinds[name]+=1
    except (OSError,RuntimeError):
        pass
out={"active_t7":dict(kinds)}
if part=='jump':
    out['controller']=messages(root/'controller.log')
    out['t7']=messages(root/'t7.log')
    hist=root/'occupancy.jsonl'
    if hist.exists(): out['last_occupancy']=json.loads(hist.read_text().splitlines()[-1])
    out['timing_done']=[p.parent.name for p in cases.glob('*/summary.json')]
for meta in sorted(cases.glob('*/*/meta.json')):
    d=meta.parent
    ranks=list(d.glob('rank-*/stdout.log'))
    findings={}
    for p in sorted(ranks):
        for msg in messages(p):
            if len(findings)<4:
                findings.setdefault(msg,p.parent.name)
    s={"rank_logs":len(ranks),"clock_files":len(list(d.glob('rank-*/capture.clock/rank*/clock_sync_generation*.json'))),
       "record_files":len(list(d.glob('rank-*/*.records'))),"rank_errors":findings}
    latest=next(d.glob('rank-*/capture.clock/rank*/clock_drift_latest.json'),None)
    if latest:
        clock=json.loads(latest.read_text())
        models=clock["drift_models"]
        s["drift"]={"generation":clock["generation"],"states":dict(collections.Counter(x["state"] for x in models)),
                    "min_fit_points":min(x["initial_fit_samples"] for x in models),
                    "min_span_us":min(x["initial_fit_span_cycles"] for x in models)*1e6/clock["cycles_per_second"],
                    "precision_bound_ns":clock["precision_ns"]}
    if part=='jump':
        s['launcher']=messages(d/'launcher.log')
        node_errors={}
        for p in sorted(d.glob('node-*.log')):
            for msg in messages(p):
                if len(node_errors)<4: node_errors.setdefault(msg,p.name)
        s['node_errors']=node_errors
    out[str(d.relative_to(cases))]=s
print("T7 "+json.dumps(out))
"""

def main():
    args,nodes=inputs()
    with connect(args) as jump:
        stdin,stdout,_=jump.exec_command(shlex.join(["python3","-",ROOT,"jump"]),timeout=20)
        stdin.write(READER)
        stdin.channel.shutdown_write()
        value=stdout.read().decode()
        if stdout.channel.recv_exit_status(): raise RuntimeError("controller diagnostic failed")
        result={"jump":json.loads(value.split("T7 ",1)[1])}
        def node_report(node):
            rows=execute(jump,node,["python3","-",ROOT,"node"],
                         data=READER.encode(),timeout=30)
            return node,json.loads(rows[-1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            result["nodes"]=dict(pool.map(node_report,nodes))
    print(json.dumps(result,separators=(",",":")))

if __name__=="__main__":
    main()
