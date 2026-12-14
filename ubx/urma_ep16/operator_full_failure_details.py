"""只读汇总指定完整算子trial的末条轮次、CQ/接收状态和时钟入核偏差。"""
import argparse
import json
from pathlib import Path
import re
import runpy

QUERY=r'''from collections import Counter
from decimal import Decimal,localcontext
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2]
folder=root/('operator-full-'+trial)/'groups4-bs512'
ranks=[];entries=[];targets=[]
for rank in range(16):
    path=folder/f'rank{rank}.jsonl'
    if not path.is_file():ranks.append(dict(rank=rank,records=0));continue
    rows=[json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows:ranks.append(dict(rank=rank,records=0));continue
    row=rows[-1];cores=row['cores'];queues=row['queues']
    item=dict(rank=rank,records=len(rows),round=row['round'],verified=row['verified'],
        full_elapsed_us=row['full_elapsed_us'],trace_enabled=row['trace_enabled'],
        core_status_by_role={role:dict(Counter(str(core['status']) for core in cores if core['role']==role))
                             for role in ('urma','rdma','receiver')},
        queue_status_by_transport={role:dict(Counter(str(queue['status']) for queue in queues if
            ('rdma' if queue['core']%8>=4 else 'urma')==role)) for role in ('urma','rdma')},
        receiver_status=dict(Counter(str(value) for value in row['receiver_status'])))
    failed=[queue for queue in queues if queue['status']]
    item['failed_queues']=len(failed)
    item['failed_peers']=sorted({queue['peer'] for queue in failed})
    if rank in (0,6,7,12):
        item['queue_samples']=[{key:queue.get(key) for key in ('core','local_queue','peer','status','requests','completed','producer','cq_observed','polls')} for queue in failed[:2]]
    snapshot=folder/f'rank{rank}.jsonl.failure.json'
    if snapshot.is_file():
        data=json.loads(snapshot.read_text())
        item['runtime_rc']={key:data.get(key) for key in ('launch_rc','sync_rc','core_read_rc','queue_read_rc','receiver_read_rc')}
    if row.get('clock_aligned'):
        model=row['clock_model'];target=row['clock_target'];begin=min(core['begin'] for core in cores)
        with localcontext() as context:
            context.prec=40
            tick=Decimal(begin)
            corrected=tick+Decimal(str(model['offset']))+Decimal(str(model['rate']))*(tick-model['anchor'])
            lag=float((corrected-target)/1000)
        item['clock_entry_lag_us']=lag;entries.append(lag);targets.append(target)
    ranks.append(item)
out=dict(saved_only=True,evidence=str(folder),ranks=ranks)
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
    Path('server188-full-'+trial+'-details.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,'saved failure details unavailable'
    out=json.loads(result.stdout)
    value=json.dumps(out,separators=(',',':'))
    assert len(value.encode())<11000
    print(value)


if __name__=='__main__':
    main()
