"""只读汇总完整算子的CQ失败和本rank全核同步顺序，不启动或重放工作负载。"""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY = r'''from collections import Counter
from decimal import Decimal,localcontext
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2]
folder=root/('operator-full-'+trial)/'groups4-bs512'
ranks=[];totals={name:Counter() for name in ('urma','rdma')};entries=[];targets=[]
for rank in range(16):
    path=folder/f'rank{rank}.jsonl'
    rows=[json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []
    if not rows:ranks.append(dict(rank=rank,records=0));continue
    row=rows[-1];cores=row['cores'];queues=row['queues']
    begin=min(core['begin'] for core in cores)
    latest_arrival=max(core['end'] for core in cores)
    releases=[core['local_sync_end'] for core in cores]
    cq={}
    for role in ('urma','rdma'):
        selected=[q for q in queues if ('rdma' if q['core']%8>=4 else 'urma')==role]
        counts=Counter(str(q['status']) for q in selected);totals[role].update(counts)
        failed=[q for q in selected if q['status']]
        cq[role]=dict(status=dict(counts),failed_without_cq=sum(q['cq_observed']==0 for q in failed),
            failed_peers=sorted({q['peer'] for q in failed}),
            max_poll_us=max((q['cq_poll_end']-q['cq_poll_begin'])/1000 for q in selected))
    item=dict(rank=rank,records=len(rows),round=row['round'],verified=row['verified'],
        rank_us=row['rank_elapsed_us'],work_end_us=(latest_arrival-begin)/1000,
        first_sync_return_us=(min(releases)-begin)/1000,
        max_sync_wait_us=max(core['local_sync_end']-core['end'] for core in cores)/1000,
        all_cores_released=len(cores)==56 and all(releases),
        release_after_all_arrived=min(releases)>=latest_arrival,
        barrier_after_rank=row['barrier'][0]>=max(releases),cq=cq,
        core_status={role:dict(Counter(str(c['status']) for c in cores if c['role']==role)) for role in ('urma','rdma','receiver')},
        trace_dropped=sum(core['dropped'] for core in cores))
    snapshot=folder/f'rank{rank}.jsonl.failure.json'
    if snapshot.is_file():
        data=json.loads(snapshot.read_text())
        item['runtime_rc']=[data.get(key) for key in ('launch_rc','sync_rc','core_read_rc','queue_read_rc','receiver_read_rc')]
    if row.get('clock_aligned'):
        model=row['clock_model'];target=row['clock_target']
        with localcontext() as context:
            context.prec=40;tick=Decimal(begin)
            corrected=tick+Decimal(str(model['offset']))+Decimal(str(model['rate']))*(tick-model['anchor'])
            entries.append(float((corrected-target)/1000));targets.append(target)
    ranks.append(item)
out=dict(read_only=True,new_workload_launched=False,evidence=str(folder),ranks=ranks,
    queue_totals={name:dict(value) for name,value in totals.items()})
if entries:out['clock_entry']=dict(ranks=len(entries),shared_target=len(set(targets))==1,min_us=min(entries),max_us=max(entries),spread_us=max(entries)-min(entries))
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188'
    revision,trial=args['revision'],args['trial']
    assert re.fullmatch('[0-9a-f]{40}',revision) and re.fullmatch('trial[0-9]+',trial)
    remote=runpy.run_path(str(Path(__file__).with_name('operator_full_run.py')))['remote']
    result=remote(args['host'],['python3','-I','-','/root/ubx-ep16-urma-'+revision[:12],trial],QUERY.encode(),timeout=90)
    Path('server188-full-'+trial+'-sync-details.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved sync details unavailable'
    out=json.loads(result.stdout);value=json.dumps(out,separators=(',',':'))
    assert len(value.encode())<11000
    print(value)


if __name__=='__main__':
    main()
