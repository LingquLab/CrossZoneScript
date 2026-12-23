"""只读统计已提交且尚未观察到尾 CQE 的 Jetty 数，不启动 NPU 或修改样本。"""
import bisect, decimal, hashlib, json, math, statistics
from pathlib import Path
SPECS = [{'id': 'abcabc_16_wqe8', 'order': 'ABCABC', 'revision': '6551c92e40c857e4a1a4d7de9c6320902665d302', 'directory': '/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG/shared-jetty48-abcabc-wqe8-across-matrix/same_zone_across_4p/wqe8/tokens768/attempt-20261223T104335/output/wqe8/same_zone_across_4p/tokens768', 'tokens': 768, 'group': 8, 'system_mean_us': 56.616389674482456}, {'id': 'abcabc_32_wqe16', 'order': 'ABCABC', 'revision': '6551c92e40c857e4a1a4d7de9c6320902665d302', 'directory': '/root/ubx79-shared48-abcabc-6551c92-LvIJl2iG/shared-jetty48-abcabc-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens1536/attempt-20261223T103501/output/wqe16/same_zone_across_4p/tokens1536', 'tokens': 1536, 'group': 16, 'system_mean_us': 106.25299781974338}, {'id': 'aabbcc_16_wqe8', 'order': 'AABBCC', 'revision': '7efede6595227864d72e5464d1dcd641eb3855df', 'directory': '/root/ubx79-shared48-each16-7efede6-ELOToMbJ/shared-jetty48-each16-wqe8-across-matrix/same_zone_across_4p/wqe8/tokens768/attempt-20261223T100535/output/wqe8/same_zone_across_4p/tokens768', 'tokens': 768, 'group': 8, 'system_mean_us': 55.65341446871731}, {'id': 'aaaabbbbcccc_32_wqe8', 'order': 'AAAABBBBCCCC', 'revision': '7efede6595227864d72e5464d1dcd641eb3855df', 'directory': '/root/ubx79-shared48-each16-7efede6-ELOToMbJ/shared-jetty48-each32-wqe8-across-retest1-matrix/same_zone_across_4p/wqe8/tokens1536/attempt-20261223T101114/output/wqe8/same_zone_across_4p/tokens1536', 'tokens': 1536, 'group': 8, 'system_mean_us': 106.58455128609671}]
LEVELS = [0,10,50,90,99,100]
GRID = list(range(0,101,5))

def stats(v):
    return dict(min=min(v),mean=statistics.mean(v),median=statistics.median(v),max=max(v))

def correct(model, cycle):
    d=decimal.Decimal
    return d(cycle)+d(str(model['offset']))+d(str(model['rate']))*(d(cycle)-d(model['anchor']))

def window_metrics(bells,ends):
    assert len(bells)==len(ends) and all(b<e for b,e in zip(bells,ends))
    origin=min(bells)
    starts=[b-origin for b in bells]
    finish=sorted(e-origin for e in ends)
    T=finish[-1]
    n=len(ends)
    q=[finish[0] if level==0 else finish[math.ceil(n*level/100)-1] for level in LEVELS]
    curve=[sum(b<=T*j/100<e-origin for b,e in zip(starts,ends)) for j in GRID]
    # 从所有门铃/完成事件分段积分，核验平均未完成数量及首末时间边界。
    events=sorted([(b,1) for b in starts]+[(e-origin,-1) for e in ends])
    live=0; prev=events[0][0]; area=T*0
    for t,delta in events:
        area+=live*(t-prev)
        live+=delta
        assert 0<=live<=n
        prev=t
    expected=sum(e-b for b,e in zip(bells,ends))
    assert live==0 and abs(area-expected)<decimal.Decimal('0.000001')
    after_q50=sum(max(e-origin-q[2],0) for e in ends)
    after_q90=sum(max(e-origin-q[3],0) for e in ends)
    return dict(duration_us=float(T/1000),db_spread_us=float(max(starts)/1000),
                completion_us=[float(t/1000) for t in q],
                completion_fraction=[float(t/T) for t in q],
                pending_at_grid=curve,
                pending_mean=float(area/T),
                pending_fraction=float(area/(T*n)),
                pending_fraction_after_50pct_completed=float(after_q50/(T-q[2])/n) if T>q[2] else 0,
                pending_fraction_after_90pct_completed=float(after_q90/(T-q[3])/n) if T>q[3] else 0,
                time_after_50pct_completed_us=float((T-q[2])/1000),
                time_after_90pct_completed_us=float((T-q[3])/1000))

def summarize(records,n):
    out={key:stats([r[key] for r in records]) for key in
         ('duration_us','db_spread_us','pending_mean','pending_fraction',
          'pending_fraction_after_50pct_completed','pending_fraction_after_90pct_completed',
          'time_after_50pct_completed_us','time_after_90pct_completed_us')}
    out['completion_percentiles']=[dict(percent_completed=l,time_us=stats([r['completion_us'][i] for r in records]),
         fraction_of_window_mean=statistics.mean(r['completion_fraction'][i] for r in records)) for i,l in enumerate(LEVELS)]
    out['pending_curve']=[dict(window_fraction=j/100,mean=statistics.mean(r['pending_at_grid'][i] for r in records))
                           for i,j in enumerate(GRID)]
    assert out['pending_mean']['mean']<=n
    return out

def analyze(spec):
    directory=Path(spec['directory'])
    summary=json.loads((directory/'summary.json').read_text())
    receipt=json.loads((directory.parents[3]/'receipt.json').read_text())
    assert receipt['revision']==spec['revision'] and receipt['state']=='EXITED' and receipt['exit_code']==0
    assert summary['passed'] and summary['shared_jetty'] and summary['warmup']==10 and summary['measured']==50
    assert summary['tokens_per_wqe']==spec['group'] and summary['token_bytes']==4096
    assert summary['forwarders_per_rank']==48 and summary['active_qps_per_rank']==48
    assert summary['clock_aligned'] and summary['round_end_barrier'] and summary['cqes_per_qp_per_round']==1
    samples=[]; models=[]; hashes={}
    for rank in range(4):
        f=directory/f'rank{rank}.timings.jsonl'
        content=f.read_bytes(); hashes[f.name]=hashlib.sha256(content).hexdigest()
        data=[json.loads(line) for line in content.splitlines()]
        assert len(data)==60 and [r['round'] for r in data]==list(range(60))
        mf=directory/f'rank{rank}.timings.jsonl.clock.json'
        model_data=mf.read_bytes(); hashes[mf.name]=hashlib.sha256(model_data).hexdigest()
        model=json.loads(model_data)
        assert model['state']==2 and model['rank']==rank and model['frequency']==1000000000
        for row in data:
            assert row['shared_jetty'] and row['tokens_per_wqe']==spec['group'] and row['token_bytes']==4096
            assert bool(row.get('interleave_targets',False))==(spec['order']=='ABCABC')
            assert len(row['cores'])==len(row['doorbells'])==48
            assert row['drain_end']==max(e for b,e in row['cores'])
            assert all(b<db<e for (b,e),db in zip(row['cores'],row['doorbells']))
        samples.append(data); models.append(model)
    global_records=[]; local_records=[[] for _ in range(4)]
    with decimal.localcontext() as ctx:
        ctx.prec=40
        for r in range(10,60):
            assert len({samples[k][r]['clock_target'] for k in range(4)})==1
            bells=[]; ends=[]
            for k in range(4):
                row=samples[k][r]; model=models[k]
                bs=[correct(model,b) for b in row['doorbells']]
                es=[correct(model,e) for _,e in row['cores']]
                bells+=bs; ends+=es
                # 卡内用本地 tick 统计，避免将时钟映射的微小比例项加入单卡口径。
                local_records[k].append(window_metrics([decimal.Decimal(b) for b in row['doorbells']],
                                                       [decimal.Decimal(e) for _,e in row['cores']]))
            global_records.append(window_metrics(bells,ends))
    result=dict(spec,jettys_per_rank=48,ranks=4,warmup=10,measured=50,sha256=hashes,
                system=summarize(global_records,192),
                per_rank=[dict(rank=k,device=d,summary=summarize(local_records[k],48)) for k,d in enumerate([0,4,8,12])])
    assert math.isclose(result['system']['duration_us']['mean'],spec['system_mean_us'],rel_tol=1e-11)
    # 读取后重新核验文件，避免并发改动样本造成混合统计。
    for name,digest in hashes.items(): assert hashlib.sha256((directory/name).read_bytes()).hexdigest()==digest
    return result

def compact(result):
    # 全部明细保留在绿区日志，返回时把每卡曲线压成均值数组，控制消息体积。
    out=dict(result)
    out['per_rank']=[dict(rank=r['rank'],device=r['device'],
        duration_us_mean=r['summary']['duration_us']['mean'],
        pending_fraction_mean=r['summary']['pending_fraction']['mean'],
        completion_us_means=[q['time_us']['mean'] for q in r['summary']['completion_percentiles']],
        pending_curve_means=[q['mean'] for q in r['summary']['pending_curve']])
        for r in result['per_rank']]
    return out

def main():
    result=dict(metric='submitted_until_observed_tail_cqe',read_only=True,
                definition='count(doorbell <= t < software_observed_tail_cqe)',
                percentile_method='nearest rank within each round, then aggregate 50 rounds',
                grid_definition='each round normalized from earliest doorbell to latest tail CQE; sample at 0..100% in 5% steps',
                caveat='This counts outstanding Jettys, not hardware instantaneous traffic; each shared Jetty covers 3 peers.',
                cases=[compact(analyze(s)) for s in SPECS])
    # 仅压缩导出小数精度；所有极值、积分和统计在此前按完整精度完成。
    def rounded(value):
        if isinstance(value,float): return round(value,6)
        if isinstance(value,list): return [rounded(x) for x in value]
        if isinstance(value,dict): return {k:rounded(x) for k,x in value.items()}
        return value
    result=rounded(result)
    encoded=json.dumps(result)
    assert len(encoded.encode())<27000
    print(encoded)

if __name__=='__main__': main()
