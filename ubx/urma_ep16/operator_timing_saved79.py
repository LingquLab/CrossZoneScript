"""只读分析 .79 固定 trial 的 ACL、核内记录及末轮 trace，不运行设备任务。"""
import argparse
import json
from pathlib import Path
import runpy

QUERY = r'''import hashlib,json,pathlib,statistics
root=pathlib.Path('/root/ubx-ep16-urma-bac66bbde93c')
assert (root/'build-revision').read_text().strip()=='bac66bbde93c4455b5612d65bf5235e87ac4337a'
assert hashlib.sha256((root/'dispatch-build/ubx_operator_head.o').read_bytes()).hexdigest()=='d6e690205584fa39df74e30630a6572929d4e656fc2165c8fe37d863f3d7d6b9'
folder=root/'operator-full-trial1/groups4-bs512'
def median(values):return round(statistics.median(values),6)
def bounds(row):
    begin=min(core['begin'] for core in row['cores'])
    receiver=max(core['end'] for core in row['cores'] if core['core']>=32)
    cq=max(queue['cq_poll_end'] for queue in row['queues'])
    work=(max(receiver,cq)-begin)/1000
    return begin,work
normal=[];last=[]
for rank in range(16):
    rows=[json.loads(line) for line in (folder/f'rank{rank}.jsonl').read_text().splitlines()]
    assert [row['round'] for row in rows]==list(range(61)) and all(row['verified'] for row in rows)
    measured=rows[10:60]
    normal.append(dict(rank=rank,acl_median_us=median([row['full_elapsed_us'] for row in measured]),
        recorded_work_median_us=median([bounds(row)[1] for row in measured]),
        paired_residual_median_us=median([row['full_elapsed_us']-bounds(row)[1] for row in measured])))
    row=rows[60];begin,work=bounds(row)
    events=[json.loads(line) for line in (folder/f'rank{rank}.jsonl.trace.jsonl').read_text().splitlines()]
    assert events and all(event['round']==60 for event in events)
    first=min(event['tick'] for event in events)
    final=max(events,key=lambda event:event['tick'])
    ends=[event for event in events if event['meta']&65535==66]
    assert {event['core'] for event in ends}==set(range(56))
    per_role={name:round((max(event['tick'] for event in ends if condition(event['core']))-first)/1000,6)
        for name,condition in [('urma',lambda core:core<32 and core%8<4),
                               ('rdma',lambda core:core<32 and core%8>=4),
                               ('receiver',lambda core:core>=32)]}
    trace_span=(final['tick']-first)/1000
    barrier=row['barrier']
    last.append(dict(rank=rank,round=60,acl_us=row['full_elapsed_us'],
        trace_span_us=round(trace_span,6),acl_minus_trace_us=round(row['full_elapsed_us']-trace_span,6),
        trace_origin_after_core_begin_us=round((first-begin)/1000,6),
        last_core=final['core'],last_stage=final['meta']&65535,
        role_round_end_us=per_role,recorded_work_us=round(work,6),
        barrier_begin_after_core_begin_us=round((barrier[0]-begin)/1000,6),
        barrier_us=round((barrier[1]-barrier[0])/1000,6)))
out=dict(read_only=True,host='root@90.90.93.79',revision='bac66bbde93c4455b5612d65bf5235e87ac4337a',
    evidence=str(folder),normal_rounds='10..59',trace_round=60,
    normal_aggregate={key:median([row[key] for row in normal]) for key in normal[0] if key!='rank'},
    trace_aggregate={key:median([row[key] for row in last]) for key in ('acl_us','trace_span_us','acl_minus_trace_us','recorded_work_us')},
    normal_per_rank=normal,trace_per_rank=last)
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79'
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-I','-'],QUERY.encode(),timeout=120)
    Path('server79-bac66bb-trial1-timing.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved timing analysis failed; logs retained'
    value=json.loads(result.stdout)
    output=json.dumps(value,separators=(',',':'))
    assert len(output.encode())<11000
    print(output)


if __name__=='__main__':
    main()
