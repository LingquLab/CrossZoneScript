"""只读统计trial3正常50轮的rank均值、P95和每轮最慢rank耗时。"""
import argparse
import json
from pathlib import Path
import runpy

QUERY=r'''import json,math,pathlib,statistics
root=pathlib.Path('/root/ubx-ep16-urma-8c9b4181d8bd')
assert (root/'build-revision').read_text().strip()=='8c9b4181d8bdd9b55b4a1f338a877ce666346cfa'
folder=root/'operator-full-trial3/groups4-bs512'
summary=json.loads((folder/'summary.json').read_text())
assert summary['status']=='PASS' and summary['clock_alignment']['enabled']
def p95(values):
    values=sorted(values);position=(len(values)-1)*.95;low=math.floor(position);high=math.ceil(position)
    return values[low]+(values[high]-values[low])*(position-low)
def stats(values):
    assert values and all(math.isfinite(value) and value>0 for value in values)
    return dict(samples=len(values),mean_us=statistics.mean(values),p95_us=p95(values),
                min_us=min(values),max_us=max(values))
rows={};per_rank=[];pooled=[]
for rank in range(16):
    records=[json.loads(line) for line in (folder/f'rank{rank}.jsonl').read_text().splitlines()]
    assert [row['round'] for row in records]==list(range(61)) and all(row['verified'] for row in records)
    rows[rank]=records
    measured=records[10:60]
    assert len(measured)==50 and not any(row['trace_enabled'] for row in measured)
    values=[row['full_elapsed_us'] for row in measured]
    pooled.extend(values);per_rank.append(dict(rank=rank,**stats(values)))
slowest=[]
for index in range(10,60):
    assert len({rows[rank][index]['clock_target'] for rank in range(16)})==1
    rank=max(range(16),key=lambda rank:rows[rank][index]['full_elapsed_us'])
    slowest.append(dict(round=index,rank=rank,elapsed_us=rows[rank][index]['full_elapsed_us']))
out=dict(read_only=True,revision='8c9b4181d8bdd9b55b4a1f338a877ce666346cfa',trial='trial3',
    measured_rounds='10..59',rank_count=16,metric='full_elapsed_us',
    scope='ACL event interval; calibration, sleep_at, independent barrier and Host validation/download excluded',
    p95_method='linear interpolation at (N-1)*0.95',rank_samples=stats(pooled),per_rank=per_rank,
    mean_of_rank_means_us=statistics.mean(row['mean_us'] for row in per_rank),
    slowest_rank_per_round=stats([row['elapsed_us'] for row in slowest]),
    slowest_round=max(slowest,key=lambda row:row['elapsed_us']))
print(json.dumps(out,separators=(',',':')))
'''

TAIL_QUERY=QUERY.rsplit("print(json.dumps(out,separators=(',',':')))",1)[0]+r'''
import importlib.util
runner_path=root/'source/dispatch/dispatch-release/tests/hardware/run_operator_full.py'
spec=importlib.util.spec_from_file_location('measured_runner',runner_path)
runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
rounds=[];paired_gaps=[]
for index in range(10,60):
    current=[rows[rank][index] for rank in range(16)]
    values=[row['full_elapsed_us'] for row in current]
    metrics=[runner.round_metrics(row) for row in current]
    entries=[runner.clock_time_us(row,min(core['begin'] for core in row['cores'])) for row in current]
    work=[]
    for row in current:
        begin=min(core['begin'] for core in row['cores'])
        last=max(max(core['end'] for core in row['cores'] if core['core']>=32),
                 max(queue['cq_poll_end'] for queue in row['queues']))
        work.append((last-begin)/1000)
    gaps=[value-duration for value,duration in zip(values,work)];paired_gaps.extend(gaps)
    rounds.append(dict(round=index,acl_mean=statistics.mean(values),acl_min=min(values),acl_max=max(values),
        ranks_gt150=sum(value>150 for value in values),ranks_gt250=sum(value>250 for value in values),
        work_mean=statistics.mean(work),acl_minus_work_mean=statistics.mean(gaps),
        receiver_mean=statistics.mean(metric['receiver_output_complete_us'] for metric in metrics),
        urma_cq_mean=statistics.mean(metric['urma_doorbell_to_cq_us'] for metric in metrics),
        rdma_cq_mean=statistics.mean(metric['rdma_doorbell_to_cq_us'] for metric in metrics),
        last_doorbell_mean=statistics.mean(metric['head_last_doorbell_us'] for metric in metrics),
        entry_spread=max(entries)-min(entries)))
def rounded(row):return {key:round(value,3) if isinstance(value,float) else value for key,value in row.items()}
bands=[]
for low,high in ((0,110),(110,150),(150,200),(200,300),(300,float('inf'))):
    values=[value for value in pooled if low<=value<high]
    bands.append(dict(range_us=str(low)+'..'+str(high),samples=len(values),
        mean_us=round(statistics.mean(values),3) if values else None,
        sum_share_pct=round(sum(values)/sum(pooled)*100,3)))
top=sorted(rounds,key=lambda row:row['acl_mean'],reverse=True)
baseline=[row for row in rounds if row['acl_mean']<110]
result=dict(read_only=True,trial='trial3',rounds='10..59',samples=800,
    pooled_mean_us=statistics.mean(pooled),pooled_median_us=statistics.median(pooled),bands=bands,
    round_mean_below110=dict(rounds=len(baseline),mean_us=statistics.mean(row['acl_mean'] for row in baseline) if baseline else None),
    elevated_rounds=[row['round'] for row in rounds if row['acl_mean']>150],
    top12_rounds=[rounded(row) for row in top[:12]],
    round_means=[[row['round'],round(row['acl_mean'],3),row['ranks_gt150']] for row in rounds],
    timing_boundary=dict(mean_acl_minus_work_us=statistics.mean(paired_gaps),
                         p95_acl_minus_work_us=p95(paired_gaps)),
    interpretation='work boundary=max(last receiver end,last CQ poll end)-earliest core begin; no barrier')
print(json.dumps(result,separators=(',',':')))
'''

DEVICE_QUERY=QUERY.split('rows={};per_rank=[];pooled=[]')[0]+r'''
def device_span(row):
    begin=min(core['begin'] for core in row['cores'])
    end=max(max(core['end'] for core in row['cores'] if core['core']>=32),
            max(queue['cq_poll_end'] for queue in row['queues']))
    return (end-begin)/1000
rows={};pooled=[];per_rank=[]
for rank in range(16):
    records=[json.loads(line) for line in (folder/f'rank{rank}.jsonl').read_text().splitlines()]
    assert [row['round'] for row in records]==list(range(61)) and all(row['verified'] for row in records)
    rows[rank]=records
    measured=records[10:60]
    assert not any(row['trace_enabled'] for row in measured)
    assert all(core['status']==0 for row in measured for core in row['cores'])
    assert all(queue['status']==0 and queue['completed']==queue['producer'] for row in measured for queue in row['queues'])
    values=[device_span(row) for row in measured];pooled.extend(values)
    per_rank.append(dict(rank=rank,**stats(values)))
maxima=[max(device_span(rows[rank][index]) for rank in range(16)) for index in range(10,60)]
traced=[]
for rank in range(16):
    events=[json.loads(line) for line in (folder/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines()]
    assert events and all(event['round']==60 for event in events)
    ends=[event for event in events if event['meta']&65535==66]
    assert len(ends)==56 and {event['core'] for event in ends}==set(range(56))
    traced.append((max(event['tick'] for event in ends)-min(event['tick'] for event in events))/1000)
out=dict(read_only=True,trial='trial3',metric='device_recorded_completion_span',measured_rounds='10..59',
    formula='(max(last receiver end,last CQ poll end)-min(core begin))/1000',
    scope='device GetSystemCycle marks only; no ACL events, sleep_at or barrier; excludes unrecorded sender drain and kernel epilogue',
    rank_samples=stats(pooled),per_rank=per_rank,slowest_rank_per_round=stats(maxima),
    thresholds={str(threshold):dict(samples=sum(value>=threshold for value in pooled),
        fraction=sum(value>=threshold for value in pooled)/len(pooled)) for threshold in (150,200,300)},
    traced_round60=dict(metric='earliest Begin to last RoundEnd; detailed trace overhead included; separate round',
                       rank_samples=stats(traced)))
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    tails=args.get('tails',False)
    device_marks=args.get('device_marks',False)
    assert isinstance(tails,bool) and isinstance(device_marks,bool) and not(tails and device_marks)
    query=DEVICE_QUERY if device_marks else TAIL_QUERY if tails else QUERY
    result=remote(args['host'],['python3','-I','-'],query.encode(),timeout=90)
    label='device-marks' if device_marks else 'tails' if tails else 'statistics'
    Path('server188-trial3-'+label+'.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved measurement statistics unavailable'
    value=json.dumps(json.loads(result.stdout),separators=(',',':'))
    assert len(value.encode())<8000
    print(value)


if __name__=='__main__':
    main()
