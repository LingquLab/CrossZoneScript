"""Summarize ABBA raw-kernel measurements and keep rank/iteration variation separate."""
import argparse
import json
from pathlib import Path
import statistics
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from analyze import describe
STATE=Path('evidence/queued-perf-v2')
ORDER=('historical','current','current','historical')


def group_summary(rows):
    durations=[v for row in rows for v in row['detail']['durations_us']]
    waits=[v for row in rows for v in row['detail']['waits_us']]
    per_rank=[]
    for row in rows:
        detail=row['detail'];duration=detail['durations_us'];start=detail['start_times_us']
        gaps=[start[i+1]-start[i]-duration[i] for i in range(24)]
        per_rank.append(dict(rank=row['rank'],block=row['block'],duration_us=describe(duration),
                             wait_us=describe(detail['waits_us']),device_task_gap_us=describe(gaps)))
    slowest_by_block={}
    for block in sorted({row['block'] for row in rows}):
        selected=[row for row in rows if row['block']==block]
        assert len(selected)==64
        values=[max(row['detail']['durations_us'][i] for row in selected) for i in range(25)]
        slowest_by_block[block]=dict(samples_us=values,stats=describe(values))
    order=sorted(per_rank,key=lambda row:row['duration_us']['median'])
    return dict(pooled_duration_us=describe(durations),pooled_wait_us=describe(waits),
        within_rank_cv_percent=describe([row['duration_us']['cv_percent'] for row in per_rank]),
        rank_median_us=describe([row['duration_us']['median'] for row in per_rank]),
        device_task_gap_us=describe([v for row in rows for v in
            [row['detail']['start_times_us'][i+1]-row['detail']['start_times_us'][i]-row['detail']['durations_us'][i] for i in range(24)]]),
        fastest_rank_captures=order[:3],slowest_rank_captures=order[-3:],
        slowest_rank_per_invocation=slowest_by_block,per_rank=per_rank)


def summarize():
    blocks=[];all_rows=[]
    for block,arm in enumerate(ORDER):
        path=STATE/f'collect_{block}_recovery.json'
        if not path.exists():path=STATE/f'collect_{block}.json'
        result=json.loads(path.read_text());assert result['all_ok']
        ranks=sorted([r for node in result['results'] for r in node['ranks']],key=lambda r:r['rank'])
        assert [r['rank'] for r in ranks]==list(range(64))
        groups={}
        for row in ranks:
            capture=row['capture']
            assert capture['arm']==arm and capture['block']==block
            assert capture['capture_calls']==30 and capture['retained_calls']==25
            assert capture['padding_shape']==[20000,30000] and capture['padding_exp_calls']==20
            assert capture['explicit_syncs_in_profile']==1 and capture['per_call_syncs']==0
            assert capture['kernel_timer_enabled'] is False and capture['metadata_allgather'] is False
            for detail in row['kernel_details']:
                assert detail['raw_count']==30 and len(detail['durations_us'])==25
                key=(detail['kernel_name'],detail['task_type'])
                entry=dict(rank=row['rank'],block=block,arm=arm,detail=detail)
                groups.setdefault(key,[]).append(entry);all_rows.append(entry)
        details=[]
        for (name,kind),rows in groups.items():
            assert len(rows)==64
            details.append(dict(kernel_name=name,task_type=kind,**group_summary(rows)))
        blocks.append(dict(block=block,arm=arm,kernel_details=details))
    arms={}
    for arm in ('historical','current'):
        groups={}
        for row in all_rows:
            if row['arm']==arm:
                key=(row['detail']['kernel_name'],row['detail']['task_type'])
                groups.setdefault(key,[]).append(row)
        arms[arm]=[dict(kernel_name=name,task_type=kind,**group_summary(rows)) for (name,kind),rows in groups.items()]
    result=dict(experiment_id=json.loads((STATE/'identity.json').read_text())['experiment_id'],
        all_ok=True,order=list(ORDER),ranks=64,retained_calls_per_rank_per_block=25,
        samples_per_rank_per_arm=50,measurement='Profiler kernel/task duration; separate tasks are not summed',
        passive_timer_enabled=False,health_warnings_ignored=True,
        config=dict(ep=64,bs=1024,topk=6,experts=384,hidden=5120,intermediate_hidden=2304,shared=1,routing='balanced'),
        blocks=blocks,arms=arms)
    (STATE/'summary.json').write_text(json.dumps(result,indent=2))
    # Return bounded statistics. Complete per-rank data remain in the saved report.
    def compact(item):
        value={k:v for k,v in item.items() if k not in ('per_rank','slowest_rank_per_invocation')}
        value['slowest_rank_per_invocation']={k:v['stats'] for k,v in item['slowest_rank_per_invocation'].items()}
        return value
    output={k:v for k,v in result.items() if k not in ('blocks','arms')}
    output['blocks']=[dict(block=b['block'],arm=b['arm'],kernel_details=[compact(d) for d in b['kernel_details']]) for b in blocks]
    output['arms']={arm:[compact(d) for d in values] for arm,values in arms.items()}
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text());assert options['action']=='summarize'
    print(json.dumps(summarize()))
