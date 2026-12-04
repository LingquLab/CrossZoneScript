"""Report normal-mode timer-on metadata separately from instrumented kernel tasks."""
import argparse
import importlib.util
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('metaopt_stats',HERE/'kernel_analysis.py')
stats=importlib.util.module_from_spec(spec);spec.loader.exec_module(stats)
describe=stats.describe
STATE=Path('evidence/metadata-packed/81e785dc30f1785fbf936c9af59ed19940a636f3/perf')
ORDER=('historical','patched','patched','historical')


def aggregate(rows):
    events=[v for row in rows for v in row['aiv_metadata']['events_us']]
    call_medians=[v for row in rows for v in row['aiv_metadata']['per_call_medians_us']]
    call_maxima=[v for row in rows for v in row['aiv_metadata']['per_call_maxima_us']]
    per_capture=[dict(rank=row['rank'],block=row['block'],
        pooled_metadata_us=row['aiv_metadata']['pooled_us'],
        per_call_core_median_us=row['aiv_metadata']['per_call_core_median_us'],
        per_call_core_max_us=row['aiv_metadata']['per_call_core_max_us']) for row in rows]
    per_rank=[]
    for rank in sorted({row['rank'] for row in rows}):
        selected=[row for row in rows if row['rank']==rank]
        per_rank.append(dict(rank=rank,
            metadata_us=describe([v for row in selected for v in row['aiv_metadata']['events_us']]),
            call_median_us=describe([v for row in selected for v in row['aiv_metadata']['per_call_medians_us']]),
            call_max_us=describe([v for row in selected for v in row['aiv_metadata']['per_call_maxima_us']])))
    ranked=sorted(per_rank,key=lambda row:row['metadata_us']['median'])
    groups={}
    for row in rows:
        for detail in row['kernel_details']:
            key=(detail['kernel_name'],detail['task_type'])
            groups.setdefault(key,[]).append((row['rank'],row['block'],detail))
    kernels=[]
    for (name,kind),values in groups.items():
        kernels.append(dict(kernel_name=name,task_type=kind,
            pooled_duration_us=describe([v for _,_,d in values for v in d['durations_us']]),
            pooled_wait_us=describe([v for _,_,d in values for v in d['waits_us']]),
            within_rank_capture_cv_percent=describe([d['duration_us']['cv_percent'] for _,_,d in values]),
            rank_capture_median_us=describe([d['duration_us']['median'] for _,_,d in values]),
            per_rank_capture=[dict(rank=r,block=b,duration_us=d['duration_us'],wait_us=d['wait_us']) for r,b,d in values]))
    validation=[check for row in rows for check in row['capture']['validation']]
    compared=[check for check in validation if not check['reference_created']]
    return dict(aiv_metadata_event_us=describe(events),
        per_call_core_median_us=describe(call_medians),per_call_core_max_us=describe(call_maxima),
        rank_median_us=describe([r['metadata_us']['median'] for r in per_rank]),
        within_rank_capture_call_median_cv_percent=describe([r['per_call_core_median_us']['cv_percent'] for r in per_capture]),
        within_core_capture_cv_percent=describe([core['stats']['cv_percent'] for row in rows for core in row['aiv_metadata']['per_core']]),
        fastest_ranks=ranked[:3],slowest_ranks=ranked[-3:],
        validation_checks=len(validation),reference_output_comparisons=len(compared),
        bitwise_equal_comparisons=sum(check['bitwise_equal'] for check in compared),
        max_abs_error=max((check['max_abs_error'] for check in compared),default=0),
        kernel_details=kernels,per_rank=per_rank,per_capture=per_capture)


def compact(value):
    return {**{key:item for key,item in value.items() if key not in ('per_rank','per_capture','kernel_details')},
        'kernel_details':[{k:v for k,v in detail.items() if k!='per_rank_capture'} for detail in value['kernel_details']]}


def summarize():
    blocks=[];all_rows=[]
    for block,arm in enumerate(ORDER):
        result=json.loads((STATE/f'collect_{block}.json').read_text());assert result['all_ok']
        ranks=sorted([row for node in result['results'] for row in node['ranks']],key=lambda r:r['rank'])
        assert [row['rank'] for row in ranks]==list(range(64))
        for row in ranks:
            capture=row['capture']
            assert row['arm']==arm and row['block']==block
            assert capture['config']['low_latency'] is False and capture['kernel_timer_enabled'] is True
            assert capture['capture_calls']==30 and capture['retained_calls']==25
            assert capture['padding_shape']==[20000,30000] and capture['padding_exp_calls']==20
            assert capture['explicit_syncs_in_profile']==1 and capture['per_call_syncs']==0
            assert row['aiv_metadata']['event_count']==800
            assert len(row['kernel_details'])>=1
            for detail in row['kernel_details']:assert detail['raw_count']==30 and len(detail['durations_us'])==25
        blocks.append(dict(block=block,arm=arm,**aggregate(ranks)))
        all_rows.extend(ranks)
    arms={arm:aggregate([row for row in all_rows if row['arm']==arm]) for arm in ('historical','patched')}
    original=arms['historical']['aiv_metadata_event_us']['median']
    patched=arms['patched']['aiv_metadata_event_us']['median']
    result=dict(experiment_id=json.loads((STATE/'identity.json').read_text())['experiment_id'],
        all_ok=True,ranks=64,order=list(ORDER),low_latency=False,passive_timer_enabled=True,
        calls_per_rank_per_arm=50,metadata_intervals_per_call=32,metadata_events_per_arm=102400,
        health_warnings_ignored=True,cross_rank_clocks_aligned=False,
        aiv_metadata_median_difference_us=patched-original,aiv_metadata_median_change_percent=(patched/original-1)*100,
        aiv_metadata_acceptance_limit_us=5.0,aiv_metadata_acceptance_passed=patched-original <= 5.0,
        measurement='AIV_METADATA local native-cycle intervals; instrumented profiler kernel tasks reported separately',
        blocks=blocks,arms=arms)
    result['per_rank_median_difference_us']=[dict(rank=a['rank'],difference_us=b['metadata_us']['median']-a['metadata_us']['median']) for a,b in zip(arms['historical']['per_rank'],arms['patched']['per_rank'])]
    (STATE/'summary.json').write_text(json.dumps(result,indent=2))
    return {**{k:v for k,v in result.items() if k not in ('blocks','arms')},
        'blocks':[compact(b) for b in blocks],
        'arms':{arm:compact(value) for arm,value in arms.items()}}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    options=json.loads(parser.parse_args().args_file.read_text());assert options['action']=='summarize'
    print(json.dumps(summarize()))
