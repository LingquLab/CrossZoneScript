"""Reduce preserved total latencies and UBX diagnostic records; CPU only."""
import collections
import csv
import json
import pathlib
import statistics
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
ROOT=BASE/'profile-83e4ce0-11'
RUN=ROOT/'results/ubx_bs32_ep32_83e4ce0_stages_11'
def quantile(xs,q):
    a=sorted(xs);p=(len(a)-1)*q;i=int(p);return a[i]+(a[min(i+1,len(a)-1)]-a[i])*(p-i)
def stats(xs):return {'n':len(xs),'mean':statistics.fmean(xs),'p50':quantile(xs,.5),'p90':quantile(xs,.9),'p99':quantile(xs,.99),'max':max(xs)}
def original():
    old=BASE/'results/ubx_bs32_ep32_83e4ce0_gid_perf_10'
    summary=old/'summary.json'
    if not summary.exists():return
    perf=json.loads(summary.read_text())['results'][0]['dispatch']
    samples=[v for rank in perf['ranks'] for v in rank['kernel_us'][-50:]]
    bins=[0,380,385,390,395,400,405,410,420,100000]
    histogram={str(a)+'..'+str(b):sum(a<=v<b for v in samples) for a,b in zip(bins,bins[1:])}
    print(json.dumps({'original_total_us':stats(samples),'histogram_us':histogram}),flush=True)
    metrics=collections.defaultdict(list)
    files=list((old/'case_00000/normal/dispatch/rank_000').rglob('kernel_details.csv'))
    for p in files:
        with p.open(encoding='utf-8-sig',newline='') as stream:
            for row in csv.DictReader(stream):
                normalized={k.lower().replace(' ',''):v for k,v in row.items() if k}
                name=normalized.get('name',normalized.get('opname',''))
                if 'dispatch' not in name:continue
                for key,value in normalized.items():
                    if any(x in key for x in ('aiv','mte','scalar','vector','icache','memory','ub_','macratio','bandwidth')):
                        try:metrics[key].append(float(value.rstrip('%')))
                        except (ValueError,AttributeError):pass
    if metrics:print(json.dumps({'rank0_saved_pipeline_metrics':{k:statistics.fmean(v[-50:]) for k,v in list(metrics.items())[:22]}}),flush=True)
def diagnostics():
    by_role=collections.defaultdict(list);critical=collections.defaultdict(list);critical_roles=collections.Counter();ranktotals=collections.defaultdict(list)
    paths=sorted(RUN.glob('case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json'))
    assert len(paths)==80, 'expected 16 local ranks x 5 diagnostic captures'
    for p in paths:
        data=json.loads(p.read_text());rows=data['records']
        assert len(rows)==56 and data['metadata']['correctness']=='passed'
        for row in rows:
            for key,value in row['stages_us'].items():by_role[row['role']+'.'+key].append(value)
        slow=max(rows,key=lambda r:r['stages_us']['total']);critical_roles[slow['role']]+=1
        ranktotals[slow['rank']].append(slow['stages_us']['total'])
        for key,value in slow['stages_us'].items():critical[slow['role']+'.'+key].append(value)
    print(json.dumps({'diagnostic_captures':len(paths),'core_samples':len(paths)*56,'critical_core_roles':dict(critical_roles),'critical_core_stage_us':{k:stats(v) for k,v in critical.items()},'role_stage_mean_us':{k:statistics.fmean(v) for k,v in by_role.items()},'per_rank_slowest_core_mean_us':{k:statistics.fmean(v) for k,v in ranktotals.items()},'instrumentation':json.loads((ROOT/'instrumentation.json').read_text())}),flush=True)
    summary=RUN/'summary.json'
    if summary.exists():
        case=json.loads(summary.read_text())['results'][0]
        print(json.dumps({'profile_build_unarmed_kernel_us':{k:v for k,v in case['dispatch'].items() if k!='ranks'},'correctness':case['correctness']}),flush=True)
if __name__=='__main__':
    import sys
    if '--original-only' in sys.argv:original()
    else:diagnostics()
