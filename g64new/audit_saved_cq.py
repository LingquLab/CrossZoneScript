"""Search only already-saved green-local device logs, never remote hardware."""
from settings import load_request,evidence_dir
from pathlib import Path
import os,json,re
args,config=load_request();e=evidence_dir(config)
candidates=[]
for root,dirs,files in os.walk(e):
 dirs[:]=[d for d in dirs if d not in ['sources','.git','sdk']]
 for name in files:
  path=Path(root)/name
  if path.suffix.lower() not in ['.log','.txt','.out','.err','.jsonl']:continue
  if re.search(r'plog|slog|device[-_]?log|driver[-_]?log|transport[-_]?log|cq[-_]?log',str(path.relative_to(e)),re.I):candidates.append(path)
selected=[]
for p in candidates:
 if p.stat().st_size>16*1024*1024:continue
 lines=p.read_text(errors='replace').splitlines()
 matches=[line[:400] for line in lines if re.search(r'CQE|CQ.*(?:status|error)|(?:QP|qp)(?:_?id)?[= :]+(?:3|19)\b|(?:URMA|UDMA).*error',line)]
 if matches:selected.append(dict(file=str(p.relative_to(e)),matches=matches[:8]))
rank=e/'cases/segments-r784-k20-r02/rank24.log'
recorded=[line[:500] for line in rank.read_text().splitlines() if 'A5 Grouped error' in line]
result=dict(saved_device_log_candidates=[str(p.relative_to(e)) for p in candidates][:30],candidate_count=len(candidates),selected=selected[:10],rank24_kernel_errors=recorded,raw_cqe_attribution_established=False,note='Green-local retained files only; no SSH and no W2 replay. detail255 alone does not distinguish poll-budget exhaustion from API status/substatus 0/255, or payload from Ready CQ. No match is absence of retained evidence, not absence of a device fault.')
(e/'saved-cq-audit.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
