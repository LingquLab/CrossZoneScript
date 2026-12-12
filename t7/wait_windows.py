"""Measure the union of final-window wait intervals per active final-reduction AIV."""
from pathlib import Path
import json
import shlex
from connection import connect, inputs
from profile_run import ROOT

ANALYSIS=r"""
import csv,json,statistics,sys
from collections import defaultdict
from pathlib import Path
results=Path(sys.argv[1])/"results"
report={}
for case,cores in (("T7-2-dedicated-final24",24),("T7-2-reuse-all64",64)):
    profile=results/case/"profile_typical"
    starts={}
    intervals=defaultdict(list)
    with (profile/"decoded_events.csv").open(newline="") as s:
        rows=csv.reader(s)
        header=next(rows)
        pos=[header.index(x) for x in ("name","rank","aiv","chunk","cycle")]
        for row in rows:
            event=row[pos[0]]
            if event not in ("final_wait_begin","final_window_ready"): continue
            rank,aiv,chunk,cycle=(int(row[i]) for i in pos[1:])
            key=rank,aiv,chunk
            if event=="final_wait_begin":
                if key in starts: raise ValueError("duplicate wait start")
                starts[key]=cycle
            else:
                start=starts.pop(key)
                if cycle<start: raise ValueError("invalid wait timestamps")
                intervals[(rank,aiv)].append((start,cycle))
    if starts or len(intervals)!=64*cores: raise ValueError("incomplete active final AIV waits")
    sums=[]
    unions=[]
    for sample in intervals.values():
        if len(sample)!=8: raise ValueError("expected eight chunk waits per final AIV")
        sums.append(sum(b-a for a,b in sample)/1000)
        merged=[]
        for a,b in sorted(sample):
            if merged and a<=merged[-1][1]: merged[-1][1]=max(merged[-1][1],b)
            else: merged.append([a,b])
        unions.append(sum(b-a for a,b in merged)/1000)
    report[case]={"aivs":len(intervals),"chunks_per_aiv":8,"sum_median_us":statistics.median(sums),
                  "union_median_us":statistics.median(unions)}
(results/"final-wait-intervals.json").write_text(json.dumps(report,indent=2))
print(json.dumps(report))
"""
if __name__=="__main__":
    args,_=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        stdin,stdout,stderr=jump.exec_command(shlex.join(["python3","-",ROOT]),timeout=600)
        stdin.write(ANALYSIS)
        stdin.channel.shutdown_write()
        data=stdout.read()
        if stdout.channel.recv_exit_status():
            raise RuntimeError("wait analysis: "+stderr.read().decode(errors="replace").splitlines()[-1][:210])
        print(json.dumps(json.loads(data)))
