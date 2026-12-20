"""Validate one calibration for every measured epoch and local Host timings."""
from pathlib import Path
import math
import re
import statistics


def clock_stats(values):
    assert values
    ordered=sorted(values)
    return {'samples':len(values),'mean':statistics.mean(values),'median':statistics.median(values),
            'p95':ordered[math.ceil(.95*len(values))-1],'min':min(values),'max':max(values)}


def read_clock_rank(path,rank,warmup,iterations,traced):
    text=Path(path).read_text(encoding='utf-8',errors='strict')
    matches=re.findall(r'^COMBINE_CLOCK rank=(\d+) epoch=(\d+) reference=(-?\d+) offset=(-?\d+) error=(-?\d+) release_skew=(-?\d+)\r?$',text,re.M)
    expected=list(range(warmup+1,iterations+1))
    parsed_clock=[tuple(map(int,row)) for row in matches]
    if [row[1] for row in parsed_clock]!=expected:
        raise ValueError('EACH_CLOCK_CALIBRATION_EPOCHS')
    models=[]
    previous=0
    for owner,epoch,reference,offset,error,skew in parsed_clock:
        if owner!=rank or reference<=previous or error<0 or skew<0:
            raise ValueError('EACH_CLOCK_CALIBRATION_CONTRACT')
        if rank==0 and (offset or error):
            raise ValueError('REFERENCE_RANK_CLOCK_MODEL')
        models.append({'epoch':epoch,'reference_tick':reference,'offset_tick':offset,
                       'error_tick':error,'release_skew_tick':skew})
        previous=reference
    hosts=re.findall(r'^COMBINE_HOST rank=(\d+) epoch=(\d+) warmup=(\d+) barrier_ns=(\d+) submit_ns=(\d+) return_ns=(\d+)\r?$',text,re.M)
    parsed=[tuple(map(int,row)) for row in hosts]
    if len(parsed)!=iterations or [r[1] for r in parsed]!=list(range(1,iterations+1)):
        raise ValueError('HOST_EPOCH_COUNT')
    for owner,epoch,w,barrier,submit,returned in parsed:
        if owner!=rank or w!=int(epoch<=warmup) or not 0<barrier<=submit<=returned:
            raise ValueError('HOST_WARMUP_OR_TIMING_CONTRACT')
    starts=re.findall(r'^COMBINE_START epoch=(\d+) first_rank=(\d+) last_rank=(\d+) entry_skew_ticks=(\d+)\r?$',text,re.M)
    if [int(r[0]) for r in starts]!=(expected if traced and rank==0 else []) or any(int(r[1])>=16 or int(r[2])>=16 for r in starts):
        raise ValueError('ENTRY_SKEW_EPOCH_CONTRACT')
    measured=parsed[warmup:]
    return {'rank':rank,'clock_align':1,'clock_align_mode':'each','calibrations':models,
            'host_epochs_checked':iterations,'warmup_checked':warmup,
            'host_barrier_to_submit_us':clock_stats([(r[4]-r[3])/1000. for r in measured]),
            'host_submit_call_us':clock_stats([(r[5]-r[4])/1000. for r in measured]),
            'entry_skew_records':[dict(zip(('epoch','first_rank','last_rank','entry_skew_ticks'),map(int,row))) for row in starts]}
