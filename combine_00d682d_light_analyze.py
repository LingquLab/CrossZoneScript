"""Parse exact official entries and validate the 128-byte light stage records."""
import csv
import json
import math
from pathlib import Path
import re
import statistics

POINTS=('entry','initialized','first_send','data_done','notify_done','first_reduce','reduce_done','c_end','exit')


def summarize(values):
    if not values or any(not math.isfinite(v) or v<=0 for v in values):raise ValueError('INVALID_DURATION_SAMPLES')
    ordered=sorted(values)
    return {'samples':len(values),'min_us':min(values),'mean_us':statistics.mean(values),
            'median_us':statistics.median(values),'p95_us':ordered[math.ceil(.95*len(values))-1],
            'max_us':max(values),'stddev_us':statistics.pstdev(values)}


def interval_stats(values):
    if not values or any(not math.isfinite(v) or v<0 for v in values):raise ValueError('INVALID_INTERVAL_SAMPLES')
    ordered=sorted(values)
    return {'samples':len(values),'mean':statistics.mean(values),'median':statistics.median(values),
            'p95':ordered[math.ceil(.95*len(values))-1],'min':min(values),'max':max(values)}


def official_samples(directory,rank,warmup,measured,kernel):
    files=sorted(Path(directory).rglob('op_summary*.csv'))
    records={};pattern=re.compile(r'(?<![A-Za-z0-9_])'+re.escape(kernel)+r'(?![A-Za-z0-9_])')
    for path in files:
        with path.open(encoding='utf-8-sig',newline='') as stream:
            reader=csv.DictReader(stream);fields=reader.fieldnames or []
            names={key.lower().replace(' ',''):key for key in fields}
            duration=names.get('taskduration(us)');start=names.get('taskstarttime(us)')
            if not duration or not start:continue
            for row in reader:
                label=' '.join(str(value) for key,value in row.items() if key and 'name' in key.lower())
                if not pattern.search(label):continue
                begin=float(row[start]);elapsed=float(row[duration])
                if not math.isfinite(begin) or not math.isfinite(elapsed) or elapsed<=0:raise ValueError('INVALID_OFFICIAL_TASK')
                key=(begin,elapsed)
                # Duplicate CSV exports are the same task, not extra iterations.
                records.setdefault(key,row)
    ordered=sorted(records)
    if len(ordered)!=warmup+measured:
        return {'rank':rank,'status':'FAIL','reason':'KERNEL_SAMPLE_COUNT','kernel':kernel,
                'expected':warmup+measured,'actual':len(ordered),'csv_files':len(files)}
    retained=ordered[warmup:];samples=[duration for _,duration in retained]
    pipeline={}
    for key in retained:
        for name,value in records[key].items():
            if not name or not re.search(r'ratio|utilization|(?:scalar|vec|mte|aiv).*?(?:time|cycle)',name,re.I):continue
            try:
                number=float(value.rstrip('%'))
                if math.isfinite(number):pipeline.setdefault(name,[]).append(number)
            except (AttributeError,ValueError):pass
    return {'rank':rank,'status':'PASS','kernel':kernel,'profiled_tasks':len(ordered),'warmup_discarded':warmup,
            'samples_us':samples,'statistics':summarize(samples),
            'pipeline_means':{name:statistics.mean(values) for name,values in pipeline.items()}}


def validate_light(record,rank):
    if not isinstance(record,dict) or set(record)!={'rank','epoch','worker','send_rows','reduce_tokens','ticks'}:
        return 'LIGHT_SCHEMA'
    if any(type(record[name]) is not int or record[name]<0 for name in ('rank','epoch','worker','send_rows','reduce_tokens')):
        return 'LIGHT_ID_OR_COVERAGE_TYPE'
    ticks=record['ticks'];worker=record['worker']
    if record['rank']!=rank or not 0<=worker<16 or not 1<=record['epoch']<=13:return 'LIGHT_IDENTITY'
    if not isinstance(ticks,list) or len(ticks)!=9 or any(type(v) is not int or v<0 for v in ticks):return 'LIGHT_TICK_LAYOUT'
    if not ticks[0] or not ticks[0]<=ticks[1]<=ticks[8]:return 'LIGHT_EVENT_ORDER'
    if worker<8:
        if record['send_rows']!=192 or record['reduce_tokens']!=0:return 'LIGHT_SEND_COVERAGE'
        if not ticks[1]<=ticks[2]<=ticks[3]<=ticks[4]<=ticks[8]:return 'LIGHT_SEND_EVENT_ORDER'
        if ticks[5] or ticks[6]:return 'LIGHT_SEND_REDUCE_EVENTS'
    else:
        if record['send_rows']!=0 or record['reduce_tokens']!=32:return 'LIGHT_REDUCE_COVERAGE'
        if not ticks[1]<=ticks[5]<=ticks[6]<=ticks[8]:return 'LIGHT_REDUCE_EVENT_ORDER'
        if any(ticks[index] for index in (2,3,4)):return 'LIGHT_REDUCE_SEND_EVENTS'
    if worker==0:
        if not ticks[1]<=ticks[7]<=ticks[8]:return 'LIGHT_CEND_ORDER'
    elif ticks[7]:return 'LIGHT_CEND_OWNER'
    return None


def read_rank(directory,rank):
    measured=10;warmup=3
    official=official_samples(directory,rank,warmup,measured,'pooled_combine_snapshot_light')
    if official['status']!='PASS':return official
    paths=list((logs/'ranks').glob('node*/rank_'+str(rank)+'.log'))
    if len(paths)!=1:return {'rank':rank,'status':'FAIL','reason':'LIGHT_LOG_MISSING'}
    records={}
    for line in paths[0].read_text(encoding='utf-8').splitlines():
        if line.startswith('COMBINE_TRACE ') or line.startswith('COMBINE_TRACE_LIGHT_INVALID'):
            return {'rank':rank,'status':'FAIL','reason':'WRONG_OR_INVALID_TRACE_MODE'}
        if not line.startswith('COMBINE_TRACE_LIGHT '):continue
        record=json.loads(line[len('COMBINE_TRACE_LIGHT '):])
        reason=validate_light(record,rank)
        if reason:return {'rank':rank,'status':'FAIL','reason':reason}
        key=(record['epoch'],record['worker'])
        if key in records:return {'rank':rank,'status':'FAIL','reason':'DUPLICATE_LIGHT_RECORD'}
        records[key]=record
    if set(records)!={(epoch,worker) for epoch in range(1,14) for worker in range(16)}:
        return {'rank':rank,'status':'FAIL','reason':'LIGHT_RECORD_COUNT','expected':208,'actual':len(records)}
    names=('initialize','send_data','send_notify','send_tail','reduce_ready_gate','reduce_active','reduce_tail')
    values={name:[] for name in names};ratios=[];clock_epochs=[]
    for epoch in range(4,14):
        selected=[records[epoch,w] for w in range(16)]
        entry=min(r['ticks'][0] for r in selected);exit=max(r['ticks'][8] for r in selected)
        ratio=(exit-entry)/1000./official['samples_us'][epoch-4]
        if not .8<=ratio<=1.1:return {'rank':rank,'status':'FAIL','reason':'SYSTEM_CLOCK_SCALE_MISMATCH','ratio':ratio}
        ratios.append(ratio);clock_epochs.append({'epoch':epoch,'entry_tick':entry,'exit_tick':exit})
        for worker,record in enumerate(selected):
            t=record['ticks'];values['initialize'].append((t[1]-t[0])/1000.)
            if worker<8:
                for name,left,right in (('send_data',1,3),('send_notify',3,4),('send_tail',4,8)):
                    values[name].append((t[right]-t[left])/1000.)
            else:
                for name,left,right in (('reduce_ready_gate',1,5),('reduce_active',5,6),('reduce_tail',6,8)):
                    values[name].append((t[right]-t[left])/1000.)
    median=official['statistics']['median_us']
    chosen=min(range(4,14),key=lambda epoch:abs(official['samples_us'][epoch-4]-median))
    selected=[records[chosen,w] for w in range(16)];origin=min(r['ticks'][0] for r in selected)
    representative={'rank':rank,'epoch':chosen,'task_duration_us':official['samples_us'][chosen-4],
                    'lanes':[{'worker':r['worker'],'send_rows':r['send_rows'],'reduce_tokens':r['reduce_tokens'],
                              'points_us':[(tick-origin)/1000. if tick else None for tick in r['ticks']]} for r in selected]}
    return {**official,'trace_kind':'light','trace_record_bytes':128,'checked_trace_records':208,
            'retained_trace_records':160,'stage_us':{name:interval_stats(samples) for name,samples in values.items()},
            'span_to_msprof_ratio':statistics.median(ratios),'span_to_msprof_ratio_range':[min(ratios),max(ratios)],
            'clock_epochs':clock_epochs,'representative':representative,
            'scope':'Stage timestamps and row/token coverage only; no per-call timers, CQ/Stop attribution or Ready observation matrix.'}
