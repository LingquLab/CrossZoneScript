"""Check saved T1 rank results and bounded job-specific diagnostics without probing devices."""
import json
from build import SESSION
from connection import connect, execute, inputs

AUDIT = r'''import json, re, shutil, subprocess, sys
from pathlib import Path
root=Path(sys.argv[1])
out=root/"results"
attempt=out/"batches-50/batch-001/T1-attempt-001"
suite=root/"src/tests/moonep_combine_ht"
sys.path.insert(0,str(suite/"perf_suite/common"))
from benchmark import latency_samples, split_batch_log
ids=json.loads((attempt/"selection.json").read_text())
manifest=json.loads((attempt/"bench/manifest.json").read_text())
warm,measured=manifest["warmup"],manifest["rounds"]
counts={cid:0 for cid in ids}
class Lines:
    def __init__(self, rows): self.rows=rows
    def read_text(self, **opts): return "\n".join(self.rows)
for rank in range(8):
    path=attempt/f"bench/batch/server-0-rank-{rank}.log"
    cases=split_batch_log(path,ids)
    for cid,lines in cases.items():
        try:
            latency_samples(Lines(lines),rank,"send",0,warm+measured,True,world=64)
        except ValueError:
            continue
        full={int(f["round"]) for line in lines for f in [dict(x.split("=",1) for x in line.split() if "=" in x)] if f.get("row_check")=="full"}
        if {0,warm+measured-1} <= full: counts[cid]+=1
events=[json.loads(l) for l in (out/"events.jsonl").read_text().splitlines() if l.strip()]
start=next(e["unix"] for e in events if e["event"]=="started" and e.get("attempt")==str(attempt))
end=next(e["unix"] for e in events if e["event"]=="killed" and e.get("path")==str(attempt))
default=int(re.search(r'set_defaults\(case_timeout=(\d+)\)',(suite/"bench_send.py").read_text())[1])
timeout_lines=(suite/"perf_suite/common/benchmark.py").read_text()
if 'str(args.case_timeout * len(cases))' not in timeout_lines: raise ValueError("unexpected timeout formula")
outcome=json.loads((attempt/"outcome.json").read_text())
journal={"state":"unavailable"}
if shutil.which("journalctl"):
    p=subprocess.run(["journalctl","--since","@"+str(end-8),"--until","@"+str(end+9),"--no-pager","-o","cat",
                      "--grep","tilexr_combine_h|tilexr_combine_ht_test|T1-attempt-001","-n","100"],capture_output=True,text=True,timeout=25)
    if p.returncode in (0,1) and not p.stderr.strip():
        rows=[l for l in p.stdout.splitlines() if re.search(r"tilexr_combine_h|T1-attempt-001",l,re.I)]
        journal={"state":"queried","name_matches":len(rows),"oom_name_matches":sum(bool(re.search('out of memory|oom.kill|killed process',l,re.I)) for l in rows),
                 "segfault_name_matches":sum(bool(re.search('segfault|core.dump',l,re.I)) for l in rows),
                 "signal_sender_lines_with_attempt_path":sum(str(attempt) in l and bool(re.search('sender|sent signal',l,re.I)) for l in rows)}
print('T7 '+json.dumps({"complete_8_rank_cases":[c for c,v in counts.items() if v==8],"warmup":warm,"measured":measured,
      "clock_align":manifest["clock_align"],"elapsed_seconds":end-start,"native_batch_timeout_seconds":default*len(ids),
      "rank_exits":outcome["rank_exits"],"journal":journal}))'''


def main():
    args,nodes=inputs()
    base=json.loads((SESSION/"build.json").read_text())["base"]
    with connect(args) as jump:
        rows=execute(jump,nodes[0],["python3","-B","-",base],data=AUDIT.encode(),timeout=55)
        if len(rows)!=1: raise RuntimeError("missing interruption audit")
        print(rows[0])


if __name__=="__main__":
    main()
