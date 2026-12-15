from pathlib import Path
import json
base=Path(cfg['root'])/cfg['run']
t=base/'traces'/'case001_bs1024_shared1'
log=(base/'worker.log').read_text(errors='replace')
counts=[]
for r in range(8*cfg['node'],8*cfg['node']+8):
    path=t/f'rank{r:04d}_timer.json'
    assert path.with_suffix('.csv').stat().st_size>0
    trace=json.loads(path.read_bytes())
    m=trace['metadata']
    assert m['timer_protocol']==11 and m['clock_alignment']
    counts.append(m['visible_event_count'])
passed='PASS' in log and 'Dispatch=inline' in log
print(json.dumps(dict(valid=passed and min(counts)>0,correctness=passed,rank_count=len(counts),events=sum(counts))))
