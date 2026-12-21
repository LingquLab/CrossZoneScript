"""Recover terminal test evidence green-locally; never rerun hardware work."""
from settings import load_request,evidence_dir
import json,re
args,config=load_request();e=evidence_dir(config)
for label in ['new-hccl-strong-r02','new-physical-correctness-r02','new-primary-scan02']:
 p=e/'cases'/(label+'-summary.json')
 if p.exists():print(json.dumps(json.loads(p.read_text())),flush=True)
 else:print(json.dumps(dict(label=label,summary_missing=True)))
 p=e/'cases'/(label+'-run.err')
 if p.exists() and p.stat().st_size:print(json.dumps(dict(label=label,run_error_tail=p.read_text(errors='replace')[-2000:])),flush=True)
if (e/'qualification.json').exists():print(json.dumps(dict(qualification=json.loads((e/'qualification.json').read_text()))),flush=True)
counts={};examples=[]
for p in sorted((e/'cases/new-primary-scan02').glob('rank*.log')):
 t=p.read_text(errors='replace');r=int(re.fullmatch(r'rank(\d+)\.log',p.name).group(1))
 counts[r]={key:len(re.findall(pattern,t)) for key,pattern in [('pass',r'PASS rank='),('samples',r'SAMPLE rank='),('checks',r'CHECK rank='),('configs',r'CONFIG_START rank='),('ends',r'CONFIG_END rank='),('models',r'CLOCK_MODEL rank='),('epochs',r'CLOCK_SCHEDULE rank=')]}
 if r in [0,1,63] or re.search(r'FAIL |MISMATCH|A5 Grouped error',t):
  selected=[s for s in t.splitlines() if re.search(r'FAIL |MISMATCH|A5 Grouped error|CONFIG_START|PASS rank|RUNNER_EXIT',s)]
  examples.append(dict(rank=r,selected=selected[-6:]))
print(json.dumps(dict(scan_rank_counts=counts,examples=examples[:8])),flush=True)
