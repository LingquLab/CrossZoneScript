#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
# 读取本次独立作业各 rank 日志，拒绝缺失参与者并汇总批耗时。
import argparse,json,re,statistics
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('directory',type=Path)
p.add_argument('--mode',choices=['perf','check','profile'],required=True)
p.add_argument('--backend',choices=['tilexr','hccl'],required=True)
p.add_argument('--rounds',type=int,default=20)
a=p.parse_args()
text='\n'.join(f.read_text(errors='replace') for f in sorted(a.directory.glob('rank*.log')))
assert not re.search(r'FAIL |MISMATCH|cleanup incomplete|unimport failed|128103|double free|invalid pointer',text,re.I),'failure marker'
passes=re.findall(r'PASS rank=(\d+) backend='+a.backend+r' mode='+a.mode,text)
assert len(passes)==32 and set(map(int,passes))==set(range(32)),('missing or duplicate terminal rank',passes)
result=dict(backend=a.backend,mode=a.mode,ranks=32,directory=str(a.directory.resolve()))
if a.mode=='check':
    checks=re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=(\d+) errors=0',text)
    pairs=[(int(r),int(i)) for r,i,b in checks]
    assert len(pairs)==32*a.rounds and set(pairs)=={(r,i) for r in range(32) for i in range(a.rounds)},'incomplete check rounds'
    result.update(rounds=a.rounds,bytes=sorted({int(b) for r,i,b in checks}))
else:
    samples=re.findall(r'SAMPLE rank=(\d+) backend='+a.backend+r' batch=(\d+) event_us=([\d.e+\-]+) wall_us=([\d.e+\-]+)',text)
    batches=1 if a.mode=='profile' else 7
    assert len(samples)==32*batches,'missing samples'
    assert {(int(r),int(b)) for r,b,e,w in samples}=={(r,b) for r in range(32) for b in range(batches)},'duplicate or missing rank/batch'
    event=[max(float(e) for r,b,e,w in samples if int(b)==i) for i in range(batches)]
    wall=[max(float(w) for r,b,e,w in samples if int(b)==i) for i in range(batches)]
    assert all(x>0 for x in event+wall)
    result.update(max_rank_event_us=event,max_rank_wall_us=wall)
    if a.mode=='perf': result.update(steady_event_us=statistics.median(event[-4:]),steady_wall_us=statistics.median(wall[-4:]))
print(json.dumps(result,indent=2))
