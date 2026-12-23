"""Read only the saved full5 artifacts. Cross-check raw tasks and timing."""
import collections,csv,hashlib,json,math,os,statistics,sys
from pathlib import Path
from decimal import Decimal
def read(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(tree):
    h=hashlib.sha256()
    files=sorted(f for f in tree.rglob('*') if f.is_file())
    for f in files:h.update(f.relative_to(tree).as_posix().encode()+b'\0'+f.read_bytes())
    return len(files),h.hexdigest()
def stats(values):
    xs=sorted(values)
    mu=statistics.mean(xs);sd=statistics.stdev(xs)
    assert all(math.isfinite(x) for x in xs)
    return dict(count=len(xs),mean=mu,median=statistics.median(xs),min=xs[0],max=xs[-1],
                p95=statistics.quantiles(xs,n=100,method='inclusive')[94],standard_deviation=sd,
                coefficient_of_variation=sd/mu if mu else None)
def comparison(new,old):
    for k,v in new.items():
        if v==None:assert old[k] is None
        else:assert math.isclose(old[k],v,abs_tol=1e-7,rel_tol=1e-9),(k,old[k],v)
def audit(path,tokens,workers):
    report=read(path/'analysis.json')
    assert report['status']=='PASS' and report['ranks']==64
    assert len(report['kernel_details'])==1
    name='megamoe_pooled_full5_stage4'
    rawtypes=collections.Counter();core=collections.Counter();all_d=[];all_w=[];gaps=[];deltas=[];files=[];meta_count=0
    health=[];healthy_queries=0
    for i,worker in enumerate(workers):
        node=path/'nodes'/('worker-'+str(worker))
        assert read(node/'node-status.json')['status']=='PASS'
        for device in read(node/'health.json')['devices']:
            if device['query_exit']==0:healthy_queries+=1
            for l in device['lines']:
                if any(x in l.lower() for x in ('unhealthy','warning','critical','fault','alarm')):health.append((worker,device['device'],l[:120]))
        for dev in range(8):
            rank=i*8+dev
            q=node/'ranks'/('rank%04d'%rank)
            m=read(q/'metadata.json');r=read(q/'result.json');v=read(q/'validation.json')
            assert m['tokens_per_rank']==tokens and m['rank']==rank and m['local_rank']==dev and m['node_rank']==i
            assert m['padding_shape']==[20000,30000] and m['padding_dtype']=='bfloat16'
            assert m['source_revision']==report['source_revision'] and m['hccl_collective_before_tilexr']
            assert v['end_signals_checked']==30 and v['functional_epochs']==[1,2] and v['final_output_verified']
            assert read(q/'process-complete.json')['status']=='PASS' and r['status']=='PASS'
            f=q/r['raw_profiler_file'];assert f.resolve().is_relative_to(q.resolve()) and f.name=='kernel_details.csv'
            h=sha(f);assert h==r['raw_profiler_sha256'];files.append(h)
            with f.open(encoding='utf-8-sig') as stream:rows=list(csv.DictReader(stream))
            def key(x):return Decimal(x['Start Time(us)'].strip())
            def detail(x):return x.get('Task Type') or x.get('Type') or ''
            def metadata(x):return 'AIV_METADATA' in (detail(x),x.get('Accelerator Core'))
            meta_count+=sum(metadata(x) and x['Name']==name for x in rows)
            tasks=sorted([x for x in rows if x['Name']==name and not metadata(x)],key=key)
            exp=sorted([x for x in rows if 'exp' in x['Name'].lower() and not metadata(x)],key=key)
            assert len(tasks)==30 and len(exp)==20 and max(key(x)+Decimal(x['Duration(us)']) for x in exp)<=key(tasks[0])+1
            rawtypes.update(detail(x) for x in tasks);core.update(x.get('Accelerator Core') for x in tasks)
            assert len(rawtypes)==1
            d=[float(x['Duration(us)']) for x in tasks[5:]]
            wait=[x.get('Wait Time(us)','').strip() for x in tasks[5:]]
            w=[float(x) for x in wait if x not in ('','NA','N/A','-')]
            all_d.append(d);all_w.extend(w)
            gaps.extend(float(key(y)-key(x)-Decimal(x['Duration(us)'])) for x,y in zip(tasks[5:],tasks[6:]))
            ref=report['per_rank'][rank]
            assert (ref['rank'],ref['physical_worker'],ref['local_device'])==(rank,worker,dev)
            z=next(iter(ref['task_types'].values()))
            comparison(stats(d),z['duration_us'])
            if len(w)==25:comparison(stats(w),z['wait_us'])
            else:assert z['wait_us'] is None
    times=stats(sum(all_d,[]));waits=stats(all_w) if len(all_w)==1600 else None
    mx=[max(t) for t in zip(*all_d)];mm=[statistics.mean(t) for t in zip(*all_d)]
    ref=report['kernel_details'][0]
    comparison(times,ref['pooled_duration_us'])
    comparison(stats(mx),ref['max_rank_kernel_duration_per_iteration_us'])
    if waits:comparison(waits,ref['pooled_wait_us'])
    slow=collections.Counter(max(range(64),key=lambda r:all_d[r][j]) for j in range(25))
    means=sorted((statistics.mean(x),r) for r,x in enumerate(all_d))
    def card(t):
        mean,r=t
        return dict(rank=r,worker=workers[r//8],device=r%8,mean_us=mean)
    return dict(tokens=tokens,files_verified=len(files),per_rank_recomputed=64,retained_per_rank=25,raw_types=rawtypes,accelerator_core=core,
        metadata_records=meta_count,duration_us=times,wait_us=waits,valid_wait_count=len(all_w),formal_gap_us=stats(gaps),
        slowest_per_iteration_us=stats(mx),step_means_us=[round(v,4) for v in mm],step_max_us=[round(v,4) for v in mx],
        fastest=card(means[0]),slowest=card(means[-1]),frequent_max_rank=slow.most_common(5),
        health_query_success=healthy_queries,health_lines_matching_alert_keywords=len(health),example_health_lines=health[:2],
        analysis_sha256=sha(path/'analysis.json'),sample_file_sha256=sha(path/'all-kernel-samples.csv'),
        markers=report['runtime_configuration_lines'],identity=report['binary_identity'])
def main(config):
    assert any('ma-job-4f641ec7-305a-4eee-9f78-2b663351d044' in v for k,v in os.environ.items() if 'JOB' in k)
    root=Path(config['root'])
    identity=read(root/'source-identity.json')
    assert identity['revision']=='132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff'
    headers=digest(root/'source/deep_gemm/include')
    assert headers==(94,'9c3e4b52c5a352693bfd7bb69ff5651dd3422b9e0a04908cddcdf2ba4eb59da0')
    assert sha(root/'build/full5_distributed.o')=='bdfa68c7a1127d90dde7678de4fa3a6706b60a0a4f43d14773b178f902c22438'
    assert sha(root/'build/continuous_bridge.so')=='7905470fc15e988a5055537737b9cf7cc61d9b828d14ceafcf7a1568829f96d8'
    cases=[audit(Path(c['path']),c['tokens'],c['workers']) for c in config['cases']]
    print('__AUDIT__'+json.dumps(dict(header_files_and_sha256=headers,cases=cases)))
if __name__=='__main__':main(json.loads(sys.argv[1]))
