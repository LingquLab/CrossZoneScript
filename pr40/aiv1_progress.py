"""Read one active task and its saved numeric evidence; never launch NPU work."""
from pathlib import Path
import json
run=Path('runs/ep64-pr40-aiv1-ownership-ab/1')
assert run.is_dir(), 'task execution directory not found'
report={'task':'ep64-pr40-aiv1-ownership-ab','records':[],'progress':[]}
for p in run.rglob('execution.json'):
 try:r=json.loads(p.read_text(encoding='utf-8'))
 except (OSError,ValueError):continue
 report['records'].append({k:r[k] for k in ('status','state','exit_code','started_at','finished_at') if k in r})
for p in run.rglob('stdout.log'):
 with p.open('rb') as f:
  f.seek(0,2);f.seek(max(0,f.tell()-14000));body=f.read().decode('utf-8',errors='replace')
 allowed=('DEPLOYED ','ADMISSION ','START ','TIMER_OFF ','BS128_TIMELINE ','DONE ','PAIRED_BS128_','INVALID_OWNERSHIP')
 report['progress'].extend(x[:1200] for x in body.splitlines() if x.startswith(allowed))
root=Path('pr40-aiv1-9ed05af')
report['saved_arms']=[p.stem for p in root.glob('pr40-aiv1-*.json') if not p.stem.endswith(('-occupancy','-workers'))]
report['worker_exits']={}
for p in root.glob('*-workers.json'):
 rows=json.loads(p.read_text())
 report['worker_exits'][p.stem]=[[r[0],r[1]] for r in rows]
report['progress']=report['progress'][-16:]
text=json.dumps(report,separators=(',',':'))
assert len(text.encode())<7000
print(text)
