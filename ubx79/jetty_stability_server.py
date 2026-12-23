"""比较同一批次内 Jetty 完成排名的稳定性；所有读数取已有正式轮次。"""
def ranks(values):
    ordered=sorted(range(len(values)),key=lambda i:values[i])
    result=[0.0]*len(values)
    j=0
    while j<len(ordered):
        k=j+1
        while k<len(ordered) and values[ordered[k]]==values[ordered[j]]: k+=1
        for i in ordered[j:k]: result[i]=(j+k-1)/2
        j=k
    return result

def correlation(x,y):
    mx=statistics.mean(x); my=statistics.mean(y)
    dx=[a-mx for a in x];dy=[a-my for a in y]
    norm=math.sqrt(sum(a*a for a in dx)*sum(a*a for a in dy))
    return sum(a*b for a,b in zip(dx,dy))/norm if norm else None

def spearman(x,y):
    return correlation(ranks(x),ranks(y))

def stability(vectors):
    assert len(vectors)==50
    n=len(vectors[0]); k=n//4
    orders=[ranks(row) for row in vectors]
    means=[statistics.mean(row[i] for row in orders) for i in range(n)]
    first=[statistics.mean(row[i] for row in orders[:25]) for i in range(n)]
    last=[statistics.mean(row[i] for row in orders[25:]) for i in range(n)]
    last_counts=[0.0]*n
    for row in vectors:
        winners=[i for i,v in enumerate(row) if v==max(row)]
        for i in winners: last_counts[i]+=1/len(winners)
    slowsets=[set(sorted(range(n),key=lambda i:(row[i],i))[-k:]) for row in vectors]
    overlaps=[len(a&b) for a,b in zip(slowsets,slowsets[1:])]
    corr=[spearman(a,b) for a,b in zip(vectors,vectors[1:])]
    cs=[c for c in corr if c is not None]
    slowcounts=[sum(i in ids for ids in slowsets) for i in range(n)]
    assert math.isclose(sum(last_counts),50) and sum(slowcounts)==50*k
    return dict(adjacent_spearman_mean=statistics.mean(cs) if cs else None,
                adjacent_spearman_min=min(cs) if cs else None,
                adjacent_spearman_max=max(cs) if cs else None,
                half_to_half_spearman=spearman(first,last),
                adjacent_slowest_quarter_overlap_mean=statistics.mean(overlaps),
                independent_uniform_overlap_expectation=k*k/n,
                distinct_last_finishers=sum(v>0 for v in last_counts),
                last_counts=last_counts,
                mean_completion_rank=[x+1 for x in means],
                slowest_quarter_counts=slowcounts)

def check_one(spec):
    directory=Path(spec['directory'])
    summary=json.loads((directory/'summary.json').read_text())
    receipt=json.loads((directory.parents[3]/'receipt.json').read_text())
    assert receipt['revision']==spec['revision'] and receipt['state']=='EXITED' and receipt['exit_code']==0
    assert summary['passed'] and summary['forwarders_per_rank']==48 and summary['shared_jetty']
    assert summary['tokens_per_wqe']==spec['group'] and summary['warmup']==10 and summary['measured']==50
    samples=[];models=[];hashes={}
    for rank in range(4):
        f=directory/f'rank{rank}.timings.jsonl'
        content=f.read_bytes(); hashes[f.name]=hashlib.sha256(content).hexdigest()
        rows=[json.loads(v) for v in content.splitlines()]
        mf=directory/f'rank{rank}.timings.jsonl.clock.json'
        content=mf.read_bytes(); hashes[mf.name]=hashlib.sha256(content).hexdigest()
        model=json.loads(content)
        assert len(rows)==60 and [v['round'] for v in rows]==list(range(60))
        assert model['rank']==rank and model['state']==2 and model['frequency']==1000000000
        for row in rows:
            assert len(row['cores'])==len(row['doorbells'])==48
            assert row['shared_jetty'] and row['tokens_per_wqe']==spec['group']
            assert bool(row.get('interleave_targets',False))==(spec['order']=='ABCABC')
            assert row['drain_end']==max(e for b,e in row['cores'])
            assert all(b<db<e for (b,e),db in zip(row['cores'],row['doorbells']))
        samples.append(rows);models.append(model)
    per_rank=[]
    for r,d in enumerate([0,4,8,12]):
        ends=[[e-min(row['doorbells']) for b,e in row['cores']] for row in samples[r][10:]]
        latencies=[[e-db for (b,e),db in zip(row['cores'],row['doorbells'])] for row in samples[r][10:]]
        st=stability(ends)
        lst=stability(latencies)
        ranked=sorted(range(48),key=lambda i:st['mean_completion_rank'][i],reverse=True)
        st['slowest_by_mean_rank']=ranked[:5]
        st['fastest_by_mean_rank']=ranked[-5:][::-1]
        per_rank.append(dict(rank=r,device=d,completion_order=st,
                             own_doorbell_latency_order={k:v for k,v in lst.items() if k not in
                             ('last_counts','mean_completion_rank','slowest_quarter_counts')},
                             mean_local_end_us=[statistics.mean(row[i] for row in ends)/1000 for i in range(48)]))
    globally=[];durations=[]
    with decimal.localcontext() as ctx:
        ctx.prec=40
        for j in range(10,60):
            assert len({samples[r][j]['clock_target'] for r in range(4)})==1
            ends=[correct(models[r],e) for r in range(4) for b,e in samples[r][j]['cores']]
            bells=[correct(models[r],db) for r in range(4) for db in samples[r][j]['doorbells']]
            origin=min(bells)
            globally.append([float(v-origin) for v in ends])
            durations.append(float(max(ends)-origin)/1000)
    assert math.isclose(statistics.mean(durations),spec['system_mean_us'],rel_tol=1e-11)
    g=stability(globally)
    last=g.pop('last_counts')
    g.pop('mean_completion_rank');g.pop('slowest_quarter_counts')
    g['last_finisher_counts_per_rank']=[sum(last[r*48:(r+1)*48]) for r in range(4)]
    top=sorted(range(192),key=lambda i:last[i],reverse=True)[:8]
    g['top_last_finishers']=[dict(rank=i//48,jetty=i%48,last_count=last[i]) for i in top if last[i]>0]
    for name,h in hashes.items():assert hashlib.sha256((directory/name).read_bytes()).hexdigest()==h
    return dict(spec,rounds=50,per_rank=per_rank,system=g,source_sha256=hashes)

def main_stability():
    data=[check_one(s) for s in SPECS]
    cross=[]
    for i,a in enumerate(data):
        for b in data[i+1:]:
            cross.append(dict(first=a['id'],second=b['id'],
                per_rank_mean_ranking_spearman=[spearman(x['completion_order']['mean_completion_rank'],
                      y['completion_order']['mean_completion_rank']) for x,y in zip(a['per_rank'],b['per_rank'])]))
    result=dict(read_only=True,metric='within_run_jetty_completion_rank_stability',
        rounds='10 through 59',rank_definition='1 is earliest, 48 is latest within rank; ties use midpoint',
        jetty_identity='Within each run, Jetty lane equals exclusive sender core index. Across runs compare lane indices; hardware Jetty IDs may be recreated.',
        tie_policy='last-finisher counts split equally over exact ties; slowest-quarter ties broken by lane index',
        null_reference='Independent uniformly changing slowest quarters have expected overlap 3/12 locally; this is a reference, not a fitted significance test.',
        cases=data,cross_case_rankings=cross)
    def rounded(v):
        if isinstance(v,float): return round(v,5)
        if isinstance(v,list):return [rounded(x) for x in v]
        if isinstance(v,dict):return {k:rounded(x) for k,x in v.items()}
        return v
    # 所有样本仍在计算前后逐文件核验；导出时仅合并来源校验和并去掉非必要数组。
    for case in data:
        case['source_manifest_sha256']=hashlib.sha256(json.dumps(case.pop('source_sha256'),sort_keys=True).encode()).hexdigest()
        for rank in case['per_rank']:
            rank.pop('mean_local_end_us')
    result['export_omissions']=['mean_local_end_us','individual file hashes (combined manifest hash retained)']
    txt=json.dumps(rounded(result),separators=(',',':'))
    assert len(txt.encode())<180000
    print(txt)

if __name__=='__main__':main_stability()
