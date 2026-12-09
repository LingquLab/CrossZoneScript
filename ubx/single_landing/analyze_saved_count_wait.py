"""Read saved round59 traces to compare CNT submission, sender exchange completion and receiver windows; never launch tests."""
import argparse
from decimal import Decimal,localcontext
import json
from pathlib import Path
import re
import statistics

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
namespace=Path('ep32-planning-'+candidate[:7])
state=json.loads((namespace/'matrix-state.json').read_text(encoding='utf-8'))
assert state['status'] in ('CANCELLED','EXITED','FAILED')

def correct(model,cycle):
    return cycle+Decimal(str(model['offset']))+Decimal(str(model['rate']))*(cycle-Decimal(model['anchor']))

def corrected(models,cycle):
    with localcontext() as context:
        context.prec=40
        return correct(models['bridge'],correct(models['local'],Decimal(cycle)))

def count_destination(lane,worker):
    if worker<8: return (worker//2)*4+(lane&2)+(worker&1)
    if worker<10: return (lane//4)*4+((lane^2)&2)+(worker-8)
    group=(worker-10)//2
    return (group+int(group>=lane//4))*4+((lane^2)&2)+((worker-10)&1)

def summary(values):
    return dict(min_us=round(min(values),3),mean_us=round(statistics.mean(values),3),max_us=round(max(values),3))

reports=[]
for case in state['cases']:
    if case['profile_mode']!='full': continue
    revision=case['revision']
    bs=case['bs'];collection=Path(case['collection'])
    snapshots={}
    for rank in range(32):
        directory=collection/('host'+str(rank//16))/('rank'+str(rank))
        records=json.loads((directory/'core-total-records.json').read_text(encoding='utf-8'))
        last=records[-1];assert last['round']==59
        models=json.loads((directory/'clock-models.json').read_text(encoding='utf-8'))
        trace=json.loads((directory/'dispatch.last.trace.json').read_text(encoding='utf-8'))
        assert trace['metadata']['revision']==revision and trace['metadata']['round']==59
        origin=min(core['start'] for core in last['cores'])
        events={}
        for event in trace['traceEvents']:
            if event.get('ph')!='X' or event.get('name') not in ('count_all_wait','count_rdma_send','count_local_publish','count_peer_wait'): continue
            key=(event['tid'],event['name'])
            assert key not in events
            start=origin+round(event['ts']*1000)
            end=origin+round((event['ts']+event['dur'])*1000)
            events[key]=(corrected(models,start),corrected(models,end))
        snapshots[rank]=dict(origin=corrected(models,origin),events=events)
    target=0;reference=snapshots[target]['origin']
    def time_us(timestamp): return float((timestamp-reference)/Decimal(1000))
    def window(rank,core,name):
        start,end=snapshots[rank]['events'][core,name]
        return dict(start_us=round(time_us(start),3),end_us=round(time_us(end),3),duration_us=round(float((end-start)/Decimal(1000)),3))
    senders=[];bounds=[];local_issues=[];peer_ready=[];remote_completed=[]
    for source in range(32):
        if source//16!=target//16:
            core=40+target%16
            senders.append(dict(source=source,**window(source,core,'count_rdma_send')))
            writer,worker=source,target%16
            remote_completed.append(dict(source=source,time_us=window(source,core,'count_all_wait')['start_us']))
        else:
            worker=next(w for w in range(16) if count_destination(source%16,w)==target%16)
            writer=source if worker<10 else source^2
            local_issues.append(dict(source=source,time_us=window(source,40+worker,'count_local_publish')['end_us']))
            if worker>=10:
                peer_ready.append(dict(source=source,writer_rank=writer,writer_core=40+worker,time_us=window(writer,40+worker,'count_peer_wait')['end_us']))
        start=snapshots[writer]['events'][40+worker,'count_all_wait'][0]
        bounds.append(dict(source=source,writer_rank=writer,writer_core=40+worker,time_us=round(time_us(start),3)))
    groups=[]
    for name,cores in (('payload_then_output',range(24,40)),('count_then_output',range(40,56))):
        rows=[window(target,core,'count_all_wait') for core in cores]
        groups.append(dict(group=name,start=summary([r['start_us'] for r in rows]),
            end=summary([r['end_us'] for r in rows]),duration=summary([r['duration_us'] for r in rows])))
    remote_latest=max(senders,key=lambda r:r['end_us'])
    latest_bound=max(bounds,key=lambda r:r['time_us'])
    worst=[dict(rank=rank,core=core,**window(rank,core,'count_all_wait')) for rank in range(32) for core in range(24,56)]
    worst.sort(key=lambda row:row['duration_us'],reverse=True)
    reports.append(dict(revision=revision,bs=bs,rank=target,worst_waiters=worst[:2],
        latest_local_publication=max(local_issues,key=lambda r:r['time_us']),
        latest_local_peer_ready=max(peer_ready,key=lambda r:r['time_us']),
        latest_remote_sender_receiver_entry=max(remote_completed,key=lambda r:r['time_us']),reference='rank0 first core entry; frozen clock models',
        remote_cnt_submission_end=summary([r['end_us'] for r in senders]),latest_remote_submission=remote_latest,
        sender_exchange_complete_upper_bound=latest_bound,
        receiver_groups=groups,rank0_aiv24=window(0,24,'count_all_wait'),rank0_aiv40=window(0,40,'count_all_wait')))
result=dict(source='saved baseline/candidate full-profile round59 traces only',new_tests_run=False,cases=reports,
    caveat='submission is not remote arrival; sender exchange completion is a conservative bound; individual CNT flag observations are not recorded')
(namespace/'saved-count-wait-analysis.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
compact=[]
for row in reports:
    compact.append(dict(revision=row['revision'][:7],bs=row['bs'],rank0_remote_submit_end_us=
        [row['remote_cnt_submission_end']['min_us'],row['remote_cnt_submission_end']['max_us']],
        rank0_latest_local_publication=row['latest_local_publication'],
        rank0_latest_local_peer_ready=row['latest_local_peer_ready'],
        rank0_latest_remote_sender_receiver_entry=row['latest_remote_sender_receiver_entry'],
        rank0_aiv24=row['rank0_aiv24'],rank0_aiv40=row['rank0_aiv40'],worst_waiters=row['worst_waiters']))
output=json.dumps(dict(new_tests_run=False,reference='frozen model time relative to rank0 first core entry',cases=compact,
    caveat=result['caveat']),separators=(',',':'));assert len(output.encode())<6500
print(output)
