"""Use only verified rounds and clock models to export core spans, without reconstructing stage events."""
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2]
sys.path.insert(0,str(root/'source/dispatch/dispatch-release/tests/hardware'))
from run_dispatch_ep16 import time_us
ranks=[];sizes=[];partial=[]
for rank in range(16):
    directory=case/f'rank{rank}';path=directory/'rounds.jsonl'
    rows=[];lines=path.read_text().splitlines()
    for index,line in enumerate(lines):
        try:row=json.loads(line)
        except json.JSONDecodeError:
            assert index+1==len(lines),'invalid retained record before file tail'
            partial.append(rank);break
        assert row['rank']==rank and row['round']==len(rows) and row['verified']
        assert len(row['cores'])==56 and all(a<b for a,b in row['cores'])
        rows.append(row)
    ranks.append(rows)
    events=directory/'events.bin';sizes.append(events.stat().st_size if events.is_file() else None)
common=min(len(rows) for rows in ranks)
result=dict(available=common>0,verified_rounds_per_rank=[len(rows) for rows in ranks],
    stage_event_bytes_per_rank=sizes,partial_record_tail_ranks=partial,trace_kind='verified_round_core_overview',full_stage_trace=False)
if common:
    index=common-1;trace=[];targets=set()
    for rank,rows in enumerate(ranks):
        row=rows[index];targets.add(row['clock_target'])
        model=json.loads((case/f'rank{rank}/clock.json').read_bytes())
        assert model['rank']==rank and model['state']==2 and model['frequency']==1000000000
        for core,(start,end) in enumerate(row['cores']+[row['barrier']]):
            assert start<=end
            role='sender' if core<24 else 'receiver' if core<56 else 'round_barrier'
            trace.append(dict(name='thread_name',ph='M',pid=rank,tid=core,args=dict(name=f'AIV {core} {role}')))
            begin=time_us(model,start,row['clock_target']);finish=time_us(model,end,row['clock_target'])
            trace.append(dict(name='Dispatch' if core<56 else 'Round barrier',cat=role,ph='X',pid=rank,tid=core,
                ts=begin,dur=finish-begin,args=dict(round=index,verified=True)))
    assert len(targets)==1
    content=(json.dumps(dict(traceEvents=trace,displayTimeUnit='us',otherData=dict(round=index,verified=True,
        full_stage_trace=False,note='Core start/end and barrier only; no internal stage events were retained.')),separators=(',',':'))+'\n').encode()
    target=case/f'dispatch.round{index}.core-overview.trace.json'
    if target.exists():assert target.read_bytes()==content
    else:target.write_bytes(content)
    result.update(round=index,warmup=index<10,ranks=16,dispatch_spans=16*56,barrier_spans=16,
        trace=str(target),trace_sha256=hashlib.sha256(content).hexdigest())
print(json.dumps(result,separators=(',',':')))
