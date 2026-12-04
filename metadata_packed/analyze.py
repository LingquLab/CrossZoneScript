"""Analyze fixed native timers by core/call/rank and raw profiler tasks separately."""
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import statistics

spec=importlib.util.spec_from_file_location('metaopt_kernel_analysis',Path(__file__).with_name('kernel_analysis.py'))
kernel=importlib.util.module_from_spec(spec);spec.loader.exec_module(kernel)
describe=kernel.describe


def parse_rank(directory):
    result=kernel.parse_rank(directory)
    meta=result['capture']
    assert meta['kernel_timer_enabled'] and meta['timer_readback_after_profiler_export']
    assert meta['measurement_buffers_preallocated']==30
    path=directory/'timer-fixed.json'
    raw=json.loads(path.read_text())
    assert raw['timer_protocol']==3 and raw['cycles_per_us']==1000
    assert raw['fixed_names'][1]=='AIV_METADATA' and len(raw['calls'])==30
    values=[];medians=[];maxima=[];per_core=[[] for _ in range(32)]
    csv_path=directory/'aiv_metadata.csv'
    with csv_path.open('w',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(('rank','call','retained','core','lane','family','start_cycle','end_cycle','duration_us'))
        for index,call in enumerate(raw['calls']):
            assert len(call)==96
            durations=[]
            for core in range(32):
                lane=call[core*3+1]
                assert lane[-1]==3 and 0<lane[0]<=lane[2]<=lane[3]<=lane[1]
                duration=(lane[3]-lane[2])/raw['cycles_per_us']
                writer.writerow((meta['rank'],index,index>=5,core,'AIV0','AIV_METADATA',lane[2],lane[3],duration))
                durations.append(duration)
                if index>=5:per_core[core].append(duration)
            if index>=5:
                values.extend(durations);medians.append(statistics.median(durations));maxima.append(max(durations))
    assert len(values)==800 and len(medians)==25
    result['aiv_metadata']=dict(raw_timer_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        events_per_call=32,retained_calls=25,event_count=800,pooled_us=describe(values),
        per_call_core_median_us=describe(medians),per_call_core_max_us=describe(maxima),
        per_call_medians_us=medians,per_call_maxima_us=maxima,events_us=values,
        per_core=[dict(core=core,durations_us=v,stats=describe(v)) for core,v in enumerate(per_core)])
    return result
