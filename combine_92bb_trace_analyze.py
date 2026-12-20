"""Extend the verified coarse analyzer with the exact 256-byte 92bb Trace schema."""
from collections import Counter
import json
import math
from pathlib import Path
import statistics

DETAIL_DURATIONS = ('peer_init_ticks','stop_poll_ticks','local_stop_ticks',
                    'row_metadata_ticks','slot_scan_ticks','task_load_store_ticks')
DETAIL_COUNTS = ('stop_poll_count','local_stop_count','row_batches','slot_scan_count',
                 'task_load_count','task_store_count','cq_poll_count','cq_retired_count')
DETAIL_FIELDS = DETAIL_DURATIONS+DETAIL_COUNTS+('last_rank_ready_tick','last_ready_rank')


def detail_statistics(values):
    ordered = sorted(values)
    return {'samples':len(values),'mean':statistics.mean(values),
            'median':statistics.median(values),'p95':ordered[math.ceil(.95*len(values))-1]}


def read_rank(directory,rank):
    coarse = coarse_read_rank(directory,rank)
    if coarse['status']!='PASS':
        return coarse
    paths = list((logs/'ranks').glob('node*/rank_'+str(rank)+'.log'))
    if len(paths)!=1:
        return {'rank':rank,'status':'FAIL','reason':'DETAIL_LOG_MISSING'}
    records = {}
    for line in paths[0].read_text(errors='replace').splitlines():
        if line.startswith('COMBINE_TRACE '):
            record = json.loads(line[len('COMBINE_TRACE '):])
            key = record['epoch'],record['worker']
            if key in records or record['rank']!=rank:
                return {'rank':rank,'status':'FAIL','reason':'DUPLICATE_OR_WRONG_DETAIL_ID'}
            records[key] = record
    if set(records)!={(epoch,worker) for epoch in range(1,14) for worker in range(16)}:
        return {'rank':rank,'status':'FAIL','reason':'DETAIL_RECORD_COUNT'}
    for (_,worker),record in records.items():
        detail = record.get('detail')
        if not isinstance(detail,dict) or set(detail)!=set(DETAIL_FIELDS):
            return {'rank':rank,'status':'FAIL','reason':'TRACE_256_DETAIL_SCHEMA'}
        if any(type(value) is not int or value<0 for value in detail.values()):
            return {'rank':rank,'status':'FAIL','reason':'INVALID_DETAIL_VALUE'}
        ticks = record['ticks']
        span = ticks[8]-ticks[0]
        if any(detail[name]>span for name in DETAIL_DURATIONS) or detail['peer_init_ticks']>ticks[1]-ticks[0]:
            return {'rank':rank,'status':'FAIL','reason':'DETAIL_DURATION_OUT_OF_RANGE'}
        if (detail['cq_retired_count']>detail['cq_poll_count'] or
            detail['task_store_count']>detail['task_load_count'] or
            detail['row_batches']>detail['task_load_count'] or
            detail['task_load_count']>detail['slot_scan_count']):
            return {'rank':rank,'status':'FAIL','reason':'DETAIL_COUNTER_CONTRACT'}
        if worker<8:
            if (not detail['row_batches'] or not detail['stop_poll_count'] or
                detail['last_rank_ready_tick']!=0 or detail['last_ready_rank']!=4294967295):
                return {'rank':rank,'status':'FAIL','reason':'SEND_DETAIL_CONTRACT'}
        elif not (detail['last_ready_rank']<16 and
                  ticks[1]<=detail['last_rank_ready_tick']<=ticks[5]):
            return {'rank':rank,'status':'FAIL','reason':'LAST_READY_CONTRACT'}
    duration_values = {name.removesuffix('_ticks'):[] for name in DETAIL_DURATIONS[1:]}
    duration_values.update(peer_init_send=[],peer_init_reduce=[])
    count_values = {name:[] for name in DETAIL_COUNTS}
    last_ready_counts = Counter()
    ready_lags = []
    for epoch in range(4,14):
        for worker in range(16):
            record = records[epoch,worker]
            detail = record['detail']
            duration_values['peer_init_send' if worker<8 else 'peer_init_reduce'].append(detail['peer_init_ticks']/1000.)
            if worker<8:
                for name in DETAIL_DURATIONS[1:]:
                    duration_values[name.removesuffix('_ticks')].append(detail[name]/1000.)
                for name in DETAIL_COUNTS:
                    count_values[name].append(detail[name])
            else:
                last_ready_counts[detail['last_ready_rank']] += 1
                ready_lags.append((record['ticks'][5]-detail['last_rank_ready_tick'])/1000.)
    representative = coarse['representative']
    epoch = representative['epoch']
    origin = min(records[epoch,worker]['ticks'][0] for worker in range(16))
    for lane in representative['lanes']:
        record = records[epoch,lane['worker']]
        detail = record['detail']
        lane['detail_us'] = {name.removesuffix('_ticks'):detail[name]/1000. for name in DETAIL_DURATIONS}
        lane['detail_counts'] = {name:detail[name] for name in DETAIL_COUNTS}
        lane['last_ready_rank'] = detail['last_ready_rank'] if lane['worker']>=8 else None
        lane['last_rank_ready_us'] = ((detail['last_rank_ready_tick']-origin)/1000.
                                     if lane['worker']>=8 else None)
    return {**coarse,'trace_record_bytes':256,
            'detail_us':{name:detail_statistics(values) for name,values in duration_values.items()},
            'detail_counts':{name:detail_statistics(values) for name,values in count_values.items()},
            'last_ready_rank_counts':dict(sorted(last_ready_counts.items())),
            'ready_to_first_reduce_us':detail_statistics(ready_lags),
            'detail_scope':'Send details until DataDone; peer init by role; slot_scan includes nested calls. Not additive. Last Ready is observation order, not synchronized arrival order.'}
