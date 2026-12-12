"""Summarize retained results and look for job-scoped scheduler evidence at termination."""
import json
from concurrent.futures import ThreadPoolExecutor
from connection import connect, execute, inputs
from dispatch_run import ROOT

NODE = r"""
import csv
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
index = int(sys.argv[2])
out = root / 'results-complete'
launcher = out / 'launcher' / 'mem_split'
receipt = launcher / 'exit'
exit_time = int(receipt.stat().st_mtime)
journal = shutil.which('journalctl')
association = {'receipt':receipt.read_text().strip(),'scheduler_job_id_logged':False}
text = (launcher / 'console.log').read_text(errors='replace')
job = re.search(r'\b(?:SLURM_JOB_ID|PBS_JOBID|LSB_JOBID)=(\d+(?:\.[a-zA-Z0-9_.-]+)?)\b',text)
association['scheduler_job_id_logged'] = bool(job)
if journal:
    try:
        records = subprocess.run([journal,'--no-pager','-q','-o','cat','--since',f'@{exit_time-5}',
                                  '--until',f'@{exit_time+6}','--grep',root.name],capture_output=True,
                                 text=True,errors='replace',timeout=10)
        lines = [s for s in records.stdout.splitlines() if root.name in s]
        association['job_journal_matches'] = len(lines)
        association['journal_query_exit'] = records.returncode
        reasons = {'preemption':r'\bpreempt(?:ion|ed)?\b','allocation_expired':r'allocation (?:has )?expired',
                   'walltime':r'(?:time limit|walltime) (?:exceeded|reached)',
                   'cancelled':r'\b(?:cancelled|canceled)\b','out_of_memory':r'\bout of memory\b'}
        association['job_event_reasons'] = [key for key,pattern in reasons.items()
                                             if any(re.search(pattern,s,re.I) for s in lines)]
    except subprocess.TimeoutExpired:
        association['journal_query_timeout'] = True
else:
    association['journal_available'] = False
if index:
    print('T7 '+json.dumps({'termination':association}))
    sys.exit(0)
sys.path.insert(0,str(root/'src/tools/urma_coalesce_bench'))
import run as bench
from run_dispatch_nightly import PHASES, build_matrix
rows, pending, counts = [], [], {}
for phase, config in PHASES.items():
    directory = out/phase
    phase_cases = build_matrix(phase)
    passed = 0
    for case in phase_cases:
        record = {'phase':phase,'case':case.name,'status':'incomplete','slowest_rank_p50_us':'','total_p50_GB_s_per_rank':''}
        if bench.is_case_completed(directory,case,0):
            result=json.loads((directory/case.name/'result.json').read_text())
            if (result['world'],result['warmup'],result['samples'],len(result['rounds']))!=(64,5,5,5):
                raise ValueError('Invalid retained samples in '+case.name)
            latency=result['slowest_rank_us']['p50']
            bandwidth=result['bandwidth_gb_s_per_rank']['total']['p50']
            if not all(math.isfinite(n) and n>0 for n in (latency,bandwidth)):
                raise ValueError('Invalid retained metric for '+case.name)
            record.update(status='passed',slowest_rank_p50_us=latency,total_p50_GB_s_per_rank=bandwidth)
            passed+=1
        else:
            pending.append(case.name)
        rows.append(record)
    counts[phase]={'passed':passed,'planned':len(phase_cases)}
if len(rows)!=528 or len({row['case'] for row in rows})!=528:
    raise RuntimeError('Pinned matrix differs from expected 528 cases')
csv_file=out/'nightly-case-status.csv'
tmp=csv_file.with_suffix('.csv.tmp')
with tmp.open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
tmp.replace(csv_file)
remaining=out/'remaining-cases.txt'
tmp=remaining.with_suffix('.txt.tmp')
tmp.write_text(''.join(k+'\n' for k in pending))
tmp.replace(remaining)
print('T7 '+json.dumps({'termination':association,'counts':counts,'uncompleted':len(pending),
                        'first_uncompleted':pending[:1],'last_uncompleted':pending[-1:],
                        'csv':str(csv_file),'remaining':str(remaining)}))
"""
def main():
    args,nodes=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        def read(item):
            index,node=item
            result=execute(jump,node,["python3","-B","-",ROOT,str(index)],data=NODE.encode(),timeout=70)
            return json.loads(result[-1])
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(read, enumerate(nodes)))
    print(json.dumps({"retained":{k:v for k,v in results[0].items() if k!="termination"},
                      "termination_by_node":{node:r["termination"] for node,r in zip(nodes,results)}}))
if __name__=="__main__":
    main()
