"""Export already saved source-gap captures, preserving failed status and event-loss provenance."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import socket
import sys

config=json.loads(sys.argv[1])
assert socket.gethostname()=='root-79' and config['revision']=='08c82ae4d05665f3e7610602670b92c57fab6cb4'
root=Path('/root/ubx-ep16-urma-'+config['revision'][:12])
case=root/'bs512-full-nda32p5-urma-first-doorbell-profile-capture-1'
assert case.is_dir()
receipt=json.loads((root/(case.name+'-receipt.json')).read_text())
sys.path.insert(0,str(root/'source/dispatch/dispatch-release/tests/hardware'))
from run_dispatch_ep16 import export_last_rank

result={'saved_only':True,'npu_work_launched':False,'test_passed':receipt['test_passed'],'captures':[]}
for index in (0,59):
    trace=[];targets=set();statuses=Counter();dropped=0;total=0;complete=True
    paths=[case/f'rank{rank}'/f'source-gap-round{index}.json' for rank in range(16)]
    if not all(path.is_file() for path in paths):
        result['captures'].append(dict(round=index,captured_ranks=sum(path.is_file() for path in paths)));continue
    for rank,path in enumerate(paths):
        row=json.loads(path.read_text());assert (row['rank'],row['round'],row['verified'],row['capture_only'])==(rank,index,False,True)
        data=path.with_suffix('.events.bin').read_bytes();offset=0
        assert len(row['profiles'])==len(row['event_ranges'])==len(row['cores'])==56
        for core,((start,end),profile,(at,count)) in enumerate(zip(row['cores'],row['profiles'],row['event_ranges'])):
            assert 0<start<end and at==offset and count<=profile[2]
            offset+=count*16;dropped+=profile[3];total+=count;statuses[str(profile[0])]+=1
            complete=complete and count==profile[2] and profile[3]==0
        assert offset==len(data)
        targets.add(row['clock_target'])
        model=json.loads((path.parent/'clock.json').read_text())
        before=len(trace);export_last_rank(trace,data,row,model)
        for event in trace[before:]:
            if event.get('name')=='Dispatch':
                profile=row['profiles'][event['tid']]
                event['args']=dict(status=profile[0],active=profile[1],verified=False,capture_only=True)
    assert len(targets)==1
    metadata=dict(round=index,test_passed=receipt['test_passed'],capture_only=True,output_verified=False,
                  events_complete=complete,event_dropped=dropped,core_status_counts=dict(statuses))
    target=case/f'dispatch.source-gap-round{index}.trace.json'
    data=(json.dumps(dict(traceEvents=trace,metadata=metadata),separators=(',',':'))+'\n').encode()
    target.write_bytes(data)
    item=dict(metadata,captured_ranks=16,event_count=total,trace=str(target),trace_sha256=hashlib.sha256(data).hexdigest())
    # Late polling may overflow after all first-doorbell windows were recorded.
    # Validate those windows separately and keep the full-trace loss flag visible.
    if any(event.get('name')=='urma_doorbell' for event in trace):
        try:analysis=analyze_first_doorbell(trace)
        except AssertionError as error:item['analysis_error']=str(error)[:500]
        else:
            breakdown=case/f'first-doorbell-breakdown-round{index}.json'
            breakdown.write_text(json.dumps(analysis,indent=2))
            item.update(first_interval_markers_complete=True,analysis=analysis['summary'],breakdown=str(breakdown),breakdown_sha256=hashlib.sha256(breakdown.read_bytes()).hexdigest())
    result['captures'].append(item)
print(json.dumps(result,separators=(',',':')))
