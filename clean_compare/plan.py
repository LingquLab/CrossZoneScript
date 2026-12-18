"""Pinned base-versus-clean comparison: twelve measurements in four initializations."""
import math
import statistics

MAIN='d488218ad678a81497a6422849d03894a1886b1c'
REV='5e15a3838dc6a9789bc08d4b58e158a82d68ef4e'
SIZES=[32,64,128,256,512,1024]
DEFAULT={}


def batches(completed=()):
    done=set(completed);jobs=[]
    for capacity,allowed in [(1024,[1024]),(512,[32,64,128,256,512])]:
        for name,kind,revision in [('BASE','main',MAIN),('OPT','candidate',REV)]:
            sizes=[bs for bs in allowed if name+'/bs'+str(bs) not in done]
            if sizes:jobs.append(dict(id=name+'_cap'+str(capacity)+'_scan',group=name,kind=kind,revision=revision,
                                     capacity=capacity,sizes=sizes,bs=sizes[0],variants=[dict(group=name,env={})],capture_timer1=False))
    return jobs


def aggregate(records,group_name,bs):
    assert len(records)==64 and sorted(r['rank'] for r in records)==list(range(64))
    cases=[next(c for c in r['cases'] if c['group']==group_name and c['bs']==bs) for r in records]
    assert all(c['correctness'] and c['bitwise_reference'] and c['max_diff']==0 and c['urma_rows_correct'] for c in cases)
    assert all(len(c['samples_us'])==30 and c['references']==cases[0]['references'] for c in cases)
    maxima=[max(c['samples_us'][i] for c in cases) for i in range(30)]
    assert all(math.isfinite(v) and v>0 for v in maxima)
    ordered=sorted(maxima)
    return dict(group=group_name,bs=bs,p50_us=statistics.median(maxima),p95_us=ordered[27]*.45+ordered[28]*.55,
                batch_mean_max_rank_us=max(c['batch_mean_us'] for c in cases),correctness=True,bitwise_reference=True,max_diff=0,
                urma_rows_correct=True,urma_rows_sum=sum(c['urma_rows'] for c in cases),
                expected_urma_rows_sum=sum(c['expected_urma_rows'] for c in cases))
