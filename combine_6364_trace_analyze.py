"""Validate per-AIV records and relate them to matching official task samples."""
import csv
import json
import math
from pathlib import Path
import re
import statistics

def trace_rank(directory,rank):
    official=official_samples(directory,rank,warmup=3,measured=10)
    if official['status']!='PASS':
        return official
    files=list((logs/'ranks').glob('node*/rank_'+str(rank)+'.log'))
    if len(files)!=1:
        return {'rank':rank,'status':'FAIL','reason':'RANK_TRACE_LOG_MISSING'}
    records={}
    for line in files[0].read_text(errors='replace').splitlines():
        if not line.startswith('COMBINE_TRACE '):
            continue
        record=json.loads(line[len('COMBINE_TRACE '):])
        key=(record['epoch'],record['worker'])
        if record['rank']!=rank or key in records:
            return {'rank':rank,'status':'FAIL','reason':'DUPLICATE_OR_WRONG_TRACE_ID'}
        records[key]=record
    expected={(epoch,worker) for epoch in range(1,14) for worker in range(16)}
    if set(records)!=expected:
        return {'rank':rank,'status':'FAIL','reason':'TRACE_RECORD_COUNT','actual':len(records),'expected':208}
    names=['initialize','send_data','send_notify','send_tail','reduce_ready_gate','reduce_active','reduce_tail',
           'send_submit_calls','queue_service_calls','mte_drain_calls','reduce_calls','send_unattributed']
    values={name:[] for name in names}
    spans=[]
    ratios=[]
    for epoch in range(4,14):
        lane_records=[records[epoch,worker] for worker in range(16)]
        span=(max(r['ticks'][8] for r in lane_records)-min(r['ticks'][0] for r in lane_records))/1000.
        spans.append(span)
        ratios.append(span/official['samples_us'][epoch-4])
        for worker,r in enumerate(lane_records):
            t=r['ticks']; w=r['work']
            if len(t)!=9 or len(w)!=4 or not (t[0]<=t[1]<=t[8]):
                return {'rank':rank,'status':'FAIL','reason':'INVALID_TRACE_LAYOUT_OR_ORDER'}
            values['initialize'].append((t[1]-t[0])/1000.)
            if worker<8:
                if r['send_rows']!=192 or r['reduce_tokens'] or not (t[1]<=t[2]<=t[3]<=t[4]<=t[8]):
                    return {'rank':rank,'status':'FAIL','reason':'SEND_TRACE_CONTRACT'}
                values['send_data'].append((t[3]-t[1])/1000.)
                values['send_notify'].append((t[4]-t[3])/1000.)
                values['send_tail'].append((t[8]-t[4])/1000.)
                for name,value in zip(['send_submit_calls','queue_service_calls','mte_drain_calls'],w[:3]):
                    values[name].append(value/1000.)
                values['send_unattributed'].append((t[3]-t[1]-sum(w[:3]))/1000.)
            else:
                if r['send_rows'] or r['reduce_tokens']!=32 or not (t[1]<=t[5]<=t[6]<=t[8]):
                    return {'rank':rank,'status':'FAIL','reason':'REDUCE_TRACE_CONTRACT'}
                values['reduce_ready_gate'].append((t[5]-t[1])/1000.)
                values['reduce_active'].append((t[6]-t[5])/1000.)
                values['reduce_tail'].append((t[8]-t[6])/1000.)
                values['reduce_calls'].append(w[3]/1000.)
    # 950DT documentation specifies 1000 system ticks/us. Cross-check the
    # resulting whole-record span against the same epoch's official task.
    if not all(.80<=ratio<=1.10 for ratio in ratios):
        return {'rank':rank,'status':'FAIL','reason':'SYSTEM_CLOCK_SCALE_MISMATCH',
                'ratio_min':min(ratios),'ratio_max':max(ratios)}
    stages={name:{'mean':statistics.mean(data),'median':statistics.median(data),
                  'p95':sorted(data)[math.ceil(.95*len(data))-1]} for name,data in values.items()}
    median=official['statistics']['median_us']
    epoch=min(range(4,14),key=lambda e:abs(official['samples_us'][e-4]-median))
    selected=[records[epoch,worker] for worker in range(16)]
    origin=min(r['ticks'][0] for r in selected)
    lanes=[{'worker':r['worker'],'points_us':[(tick-origin)/1000. if tick else None for tick in r['ticks']],
            'work_us':[tick/1000. for tick in r['work']]} for r in selected]
    pipeline={}
    for path in Path(directory).rglob('op_summary*.csv'):
        with path.open(encoding='utf-8-sig',newline='') as source:
            rows=list(csv.DictReader(source))
        selected_rows=[row for row in rows if 'pooled_combine_snapshot_trace' in
                       ' '.join(str(v) for k,v in row.items() if k and 'name' in k.lower())]
        if selected_rows:
            start=next(key for key in selected_rows[0] if key.lower().replace(' ','')=='taskstarttime(us)')
            selected_rows.sort(key=lambda row:float(row[start]))
        for row in selected_rows[3:]:
            for key,value in row.items():
                if not key or not re.search(r'ratio|utilization|(?:scalar|vec|mte|aiv).*?(?:time|cycle)',key,re.I):
                    continue
                try:
                    number=float(value.rstrip('%'))
                    if math.isfinite(number):
                        pipeline.setdefault(key,[]).append(number)
                except (AttributeError,ValueError):
                    pass
    return {**official,'stage_us':stages,'trace_records':len(records),'retained_trace_records':160,
            'trace_span_median_us':statistics.median(spans),'span_to_msprof_ratio':statistics.median(ratios),
            'pipeline_means':{key:statistics.mean(data) for key,data in pipeline.items()},
            'representative':{'rank':rank,'epoch':epoch,'task_duration_us':official['samples_us'][epoch-4],'lanes':lanes}}

def read_rank(directory,rank):
    return trace_rank(directory,rank)
