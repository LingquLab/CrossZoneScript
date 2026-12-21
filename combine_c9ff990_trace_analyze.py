"""Validate 512 B AIV records and target Ready stamps, on local clocks only."""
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
STOP_FIELDS = ('stop_step','stop_segment','stop_ack','stop_free','stop_notify','stop_reduce','stop_finish')
PROGRESS_COUNTS = STOP_FIELDS+('reduce_local_count','submitted_blocks','bypass_blocks','peak_pending','nonempty_drains')
PROGRESS_STAMPS = ('last_data_wqe_tick','last_data_cqe_tick','last_ack_tick')
PROGRESS_FIELDS = PROGRESS_COUNTS+('reduce_stop_ticks',)+PROGRESS_STAMPS


def detail_statistics(values):
    ordered = sorted(values)
    return {'samples':len(values),'mean':statistics.mean(values),
            'median':statistics.median(values),'p95':ordered[math.ceil(.95*len(values))-1]}


DIAGNOSTIC_FIELDS = ('config_loaded_tick','io_built_tick','peers_done_tick','first_poll_tick','last_poll_tick','inner_polls','inner_cqes','first_data_wqe_tick','data_doorbells','data_wqes','mte_send_ticks','urma_send_ticks','window_drains','wait_drains','pressure_drains','abort_drains')


def validate_diagnostics(record):
    z=record.get('diagnostics'); observed=record.get('ready_observed_ticks')
    if not isinstance(z,dict) or set(z)!=set(DIAGNOSTIC_FIELDS) or not isinstance(observed,list):
        return 'TRACE_512_DIAGNOSTIC_SCHEMA'
    if any(type(v) is not int or v<0 for v in (*z.values(),*observed)):
        return 'DIAGNOSTIC_VALUE'
    t=record['ticks'];d=record['detail']
    if not t[0]<=z['config_loaded_tick']<=z['io_built_tick']<=z['peers_done_tick']<=t[1]:
        return 'INITIALIZATION_DIAGNOSTIC_ORDER'
    if not z['inner_cqes']<=z['inner_polls']<=d['cq_poll_count'] or z['inner_cqes']>d['cq_retired_count']:
        return 'INNER_CQ_COUNTERS'
    if d['cq_poll_count']:
        if not t[1]<=z['first_poll_tick']<=z['last_poll_tick']<=t[3]: return 'CQ_POLL_STAMP_ORDER'
    elif z['first_poll_tick'] or z['last_poll_tick']: return 'UNEXPECTED_CQ_STAMP'
    m=record['progress']
    if (z['data_wqes']>record['send_rows'] or z['data_doorbells']>z['data_wqes'] or
        bool(z['data_wqes'])!=bool(z['data_doorbells']) or
        bool(z['data_doorbells'])!=bool(z['first_data_wqe_tick']) or
        bool(z['first_data_wqe_tick'])!=bool(m['last_data_wqe_tick'])):
        return 'D5_WQE_COUNTER_CONTRACT'
    if z['first_data_wqe_tick'] and not t[1]<=z['first_data_wqe_tick']<=m['last_data_wqe_tick']:
        return 'D5_FIRST_WQE_RANGE'
    if z['mte_send_ticks']+z['urma_send_ticks']>record['work'][0]:
        return 'D5_SEND_PATH_ACCUMULATION'
    if sum(z[key] for key in ('window_drains','wait_drains','pressure_drains','abort_drains'))>m['nonempty_drains']:
        return 'D5_DRAIN_ACCOUNTING'
    if record['worker']<8:
        if observed:return 'SEND_READY_OBSERVATION'
    elif (len(observed)!=16 or any(not t[1]<=v<=d['last_rank_ready_tick'] for v in observed) or
          observed[d['last_ready_rank']]!=d['last_rank_ready_tick']):
        return 'READY_OBSERVATION_CONTRACT'
    return None


def validate_record(record):
    detail = record.get('detail')
    progress = record.get('progress')
    ready = record.get('ready_submit_ticks')
    if not isinstance(detail,dict) or set(detail)!=set(DETAIL_FIELDS):
        return 'TRACE_512_DETAIL_SCHEMA'
    if not isinstance(progress,dict) or set(progress)!=set(PROGRESS_FIELDS) or not isinstance(ready,dict):
        return 'TRACE_512_PROGRESS_OR_READY_SCHEMA'
    if any(type(v) is not int or v<0 for v in (*detail.values(),*progress.values(),*ready.values())):
        return 'INVALID_TRACE_DETAIL_VALUE'
    ticks=record['ticks']; work=record['work']; worker=record['worker']
    if (len(ticks)!=9 or len(work)!=4 or
        any(type(v) is not int or v<0 for v in (*ticks,*work)) or
        not ticks[0]<=ticks[1]<=ticks[8]):
        return 'TRACE_LAYOUT_OR_ORDER'
    span=ticks[8]-ticks[0]
    if any(v>span for v in work): return 'TRACE_WORK_OUT_OF_RANGE'
    if any(detail[name]>span for name in DETAIL_DURATIONS) or detail['peer_init_ticks']>ticks[1]-ticks[0]:
        return 'DETAIL_DURATION_OUT_OF_RANGE'
    if (detail['cq_retired_count']>detail['cq_poll_count'] or detail['task_load_count'] or
        detail['task_store_count'] or detail['task_load_store_ticks'] or
        detail['row_batches']>detail['slot_scan_count']):
        return 'DETAIL_COUNTER_CONTRACT'
    if (progress['bypass_blocks']>progress['submitted_blocks'] or
        progress['peak_pending']>min(16,progress['submitted_blocks']) or
        progress['nonempty_drains']>detail['row_batches'] or
        progress['stop_ack']!=progress['submitted_blocks'] or
        progress['reduce_stop_ticks']>span or progress['reduce_local_count']!=record['reduce_tokens']):
        return 'PROGRESS_COUNTER_CONTRACT'
    if worker<8:
        if record['send_rows']!=192 or record['reduce_tokens'] or not ticks[1]<=ticks[2]<=ticks[3]<=ticks[4]<=ticks[8]:
            return 'SEND_TRACE_CONTRACT'
        if (not detail['row_batches'] or not detail['stop_poll_count'] or
            detail['last_rank_ready_tick']!=0 or detail['last_ready_rank']!=4294967295):
            return 'SEND_DETAIL_CONTRACT'
        if progress['submitted_blocks']!=12 or not progress['last_ack_tick']:
            return 'SUBMITTED_BLOCK_CONTRACT'
        wqe,cqe,ack=[progress[name] for name in PROGRESS_STAMPS]
        if bool(wqe)!=bool(cqe) or not wqe<=cqe<=ack:
            return 'DATA_COMPLETION_MILESTONE_ORDER'
        if any(v and not ticks[1]<=v<=ticks[3] for v in (wqe,cqe,ack)):
            return 'DATA_COMPLETION_MILESTONE_RANGE'
        if set(ready)!={str(peer) for peer in range(worker,16,8)}:
            return 'READY_TARGET_OWNERSHIP'
        if any(not ticks[3]<=stamp<=ticks[4] for stamp in ready.values()):
            return 'READY_SUBMISSION_RANGE'
    else:
        if record['send_rows'] or record['reduce_tokens']!=32 or not ticks[1]<=ticks[5]<=ticks[6]<=ticks[8]:
            return 'REDUCE_TRACE_CONTRACT'
        if (ready or any(progress[name] for name in ('submitted_blocks','bypass_blocks','peak_pending','nonempty_drains',*PROGRESS_STAMPS))):
            return 'REDUCE_SEND_METRICS'
        if not (detail['last_ready_rank']<16 and ticks[1]<=detail['last_rank_ready_tick']<=ticks[5]):
            return 'LAST_READY_CONTRACT'
    if worker==0 and not ticks[1]<=ticks[7]<=ticks[8]: return 'CEND_TRACE_CONTRACT'
    return None


def read_rank(directory,rank):
    coarse=coarse_read_rank(directory,rank)
    if coarse['status']!='PASS': return coarse
    files=list((logs/'ranks').glob('node*/rank_'+str(rank)+'.log'))
    if len(files)!=1: return {'rank':rank,'status':'FAIL','reason':'DETAIL_LOG_MISSING'}
    records={}
    for line in files[0].read_text(errors='replace').splitlines():
        if not line.startswith('COMBINE_TRACE '): continue
        record=json.loads(line[len('COMBINE_TRACE '):]); key=record['epoch'],record['worker']
        if key in records or record['rank']!=rank:
            return {'rank':rank,'status':'FAIL','reason':'DUPLICATE_OR_WRONG_DETAIL_ID'}
        records[key]=record
    if set(records)!={(epoch,worker) for epoch in range(1,54) for worker in range(16)}:
        return {'rank':rank,'status':'FAIL','reason':'DETAIL_RECORD_COUNT'}
    for record in records.values():
        reason=validate_record(record) or validate_diagnostics(record)
        if reason: return {'rank':rank,'status':'FAIL','reason':reason}
    durations={name.removesuffix('_ticks'):[] for name in DETAIL_DURATIONS[1:]}
    durations.update(peer_init_send=[],peer_init_reduce=[])
    counts={name:[] for name in DETAIL_COUNTS}
    progress_counts={role:{name:[] for name in PROGRESS_COUNTS} for role in ('send','reduce')}
    reduce_stops=[]; last_ready_counts=Counter(); ready_lags=[]
    milestone_values={name:[] for name in ('last_wqe_to_last_cqe','last_cqe_to_last_ack','last_ack_to_data_done',
                                         'data_done_to_ready_submit','ready_submit_to_notify_done')}
    diagnostics=[]
    for epoch in range(4,54):
        selected=[records[epoch,w] for w in range(16)]
        origin=min(r['ticks'][0] for r in selected)
        item={'rank':rank,'epoch':epoch,'task_duration_us':coarse['samples_us'][epoch-4],'send_milestones':[]}
        for worker,record in enumerate(selected):
            d=record['detail']; m=record['progress']; ticks=record['ticks']; role='send' if worker<8 else 'reduce'
            durations['peer_init_'+role].append(d['peer_init_ticks']/1000.)
            for name in PROGRESS_COUNTS: progress_counts[role][name].append(m[name])
            if worker<8:
                for name in DETAIL_DURATIONS[1:]: durations[name.removesuffix('_ticks')].append(d[name]/1000.)
                for name in DETAIL_COUNTS: counts[name].append(d[name])
                if m['last_data_wqe_tick']:
                    milestone_values['last_wqe_to_last_cqe'].append((m['last_data_cqe_tick']-m['last_data_wqe_tick'])/1000.)
                    milestone_values['last_cqe_to_last_ack'].append((m['last_ack_tick']-m['last_data_cqe_tick'])/1000.)
                milestone_values['last_ack_to_data_done'].append((ticks[3]-m['last_ack_tick'])/1000.)
                for stamp in record['ready_submit_ticks'].values():
                    milestone_values['data_done_to_ready_submit'].append((stamp-ticks[3])/1000.)
                    milestone_values['ready_submit_to_notify_done'].append((ticks[4]-stamp)/1000.)
                item['send_milestones'].append({
                    'worker':worker,'last_data_wqe_us':(m['last_data_wqe_tick']-origin)/1000. if m['last_data_wqe_tick'] else None,
                    'last_data_cqe_us':(m['last_data_cqe_tick']-origin)/1000. if m['last_data_cqe_tick'] else None,
                    'last_ack_us':(m['last_ack_tick']-origin)/1000.,'data_done_us':(ticks[3]-origin)/1000.,
                    'notify_done_us':(ticks[4]-origin)/1000.,
                    'ready_submit_us':{peer:(tick-origin)/1000. for peer,tick in record['ready_submit_ticks'].items()},
                    'submitted_blocks':m['submitted_blocks'],'bypass_blocks':m['bypass_blocks'],'peak_pending':m['peak_pending']})
            else:
                reduce_stops.append(m['reduce_stop_ticks']/1000.)
                last_ready_counts[d['last_ready_rank']]+=1
                ready_lags.append((ticks[5]-d['last_rank_ready_tick'])/1000.)
        item['reduce_first_us_range']=[min((r['ticks'][5]-origin)/1000. for r in selected[8:]),max((r['ticks'][5]-origin)/1000. for r in selected[8:])]
        item['reduce_last_ready_us_range']=[min((r['detail']['last_rank_ready_tick']-origin)/1000. for r in selected[8:]),max((r['detail']['last_rank_ready_tick']-origin)/1000. for r in selected[8:])]
        item['reduce_done_us_range']=[min((r['ticks'][6]-origin)/1000. for r in selected[8:]),max((r['ticks'][6]-origin)/1000. for r in selected[8:])]
        diagnostics.append(item)
    init_values={role:{key:[] for key in ('entry_to_config_loaded','config_to_io_built','io_to_peers_done','peers_to_initialized')} for role in ('send','reduce')}
    inner={key:[] for key in ('inner_polls','inner_cqes')}
    clock_epochs=[]
    for epoch in range(4,54):
        selected=[records[epoch,w] for w in range(16)]
        clock_epochs.append({'epoch':epoch,'entry_tick':min(r['ticks'][0] for r in selected),
            'exit_tick':max(r['ticks'][8] for r in selected),
            'ready_submit_ticks':{peer:tick for r in selected[:8] for peer,tick in r['ready_submit_ticks'].items()},
            'ready_observed_ticks':[r['ready_observed_ticks'] for r in selected[8:]]})
        for r in selected:
            z=r['diagnostics'];t=r['ticks'];role='send' if r['worker']<8 else 'reduce'
            points=(t[0],z['config_loaded_tick'],z['io_built_tick'],z['peers_done_tick'],t[1])
            for key,a,b in zip(init_values[role],points,points[1:]): init_values[role][key].append((b-a)/1000.)
            if role=='send':
                for key in inner:inner[key].append(z[key])
    representative=coarse['representative']; epoch=representative['epoch']
    origin=min(records[epoch,w]['ticks'][0] for w in range(16))
    for lane in representative['lanes']:
        record=records[epoch,lane['worker']]; d=record['detail']; m=record['progress']
        lane['detail_us']={name.removesuffix('_ticks'):d[name]/1000. for name in DETAIL_DURATIONS}
        lane['detail_counts']={name:d[name] for name in DETAIL_COUNTS}
        lane['progress_counts']={name:m[name] for name in PROGRESS_COUNTS}
        lane['reduce_stop_us']=m['reduce_stop_ticks']/1000.
        lane['progress_stamp_us']={name.removesuffix('_tick'):(m[name]-origin)/1000. if m[name] else None for name in PROGRESS_STAMPS}
        lane['ready_submit_us']={peer:(stamp-origin)/1000. for peer,stamp in record['ready_submit_ticks'].items()}
        lane['diagnostic_relative_us']={key:(value-origin)/1000. if value else None for key,value in record['diagnostics'].items() if key.endswith('_tick')}
        lane['inner_cq_counts']={key:record['diagnostics'][key] for key in ('inner_polls','inner_cqes')}
        lane['ready_observed_us']=[(value-origin)/1000. for value in record['ready_observed_ticks']]
        lane['last_ready_rank']=d['last_ready_rank'] if lane['worker']>=8 else None
        lane['last_rank_ready_us']=(d['last_rank_ready_tick']-origin)/1000. if lane['worker']>=8 else None
    paths={role:{name:[] for name in ('mte_send','urma_send')} for role in ('send','reduce')}
    d5_counts={role:{name:[] for name in ('data_doorbells','data_wqes','window_drains','wait_drains','pressure_drains','abort_drains')} for role in ('send','reduce')}
    wqe_spans=[]
    for epoch in range(4,54):
        for worker in range(16):
            rec=records[epoch,worker];z=rec['diagnostics'];role='send' if worker<8 else 'reduce'
            for name in paths[role]:paths[role][name].append(z[name+'_ticks']/1000.)
            for name in d5_counts[role]:d5_counts[role][name].append(z[name])
            if z['first_data_wqe_tick']:
                wqe_spans.append((rec['progress']['last_data_wqe_tick']-z['first_data_wqe_tick'])/1000.)
    for lane in representative['lanes']:
        z=records[representative['epoch'],lane['worker']]['diagnostics']
        lane['d5_counts']={name:z[name] for name in d5_counts['send']}
        lane['send_path_us']={name:z[name+'_ticks']/1000. for name in paths['send']}
    return {**coarse,'trace_record_bytes':512,'ready_stamp_bytes':128,'ready_stamps_checked':53*16,
            'send_path_us_by_role':{role:{name:detail_statistics(values) for name,values in fields.items()} for role,fields in paths.items()},
            'd5_counts_by_role':{role:{name:detail_statistics(values) for name,values in fields.items()} for role,fields in d5_counts.items()},
            'first_to_last_data_wqe_us':detail_statistics(wqe_spans) if wqe_spans else None,
            'detail_us':{name:detail_statistics(v) for name,v in durations.items()},
            'detail_counts':{name:detail_statistics(v) for name,v in counts.items()},
            'progress_counts_by_role':{role:{name:detail_statistics(v) for name,v in fields.items()} for role,fields in progress_counts.items()},
            'reduce_stop_us':detail_statistics(reduce_stops),
            'milestone_interval_us':{name:detail_statistics(v) for name,v in milestone_values.items() if v},
            'clock_epochs':clock_epochs,
            'init_breakdown_us_by_role':{role:{key:detail_statistics(v) for key,v in fields.items()} for role,fields in init_values.items()},
            'inner_cq_counts':{key:detail_statistics(v) for key,v in inner.items()},
            'epoch_diagnostics':diagnostics,'last_ready_rank_counts':dict(sorted(last_ready_counts.items())),
            'ready_to_first_reduce_us':detail_statistics(ready_lags),
            'detail_scope':'D5 extends diagnostics in the same 512 B record. Path durations are nested call intervals, not exclusive hardware activity. D1 Send details until DataDone, D3 stop-site counts cover the full kernel. slot_scan includes children but excludes independent Free/retirement checks. Ready stamps are local submissions, not remote visibility. No cross-rank clock subtraction.'}
