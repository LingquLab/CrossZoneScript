"""只读区分 host 顺序启动、设备端实际发送时差和完成时差。"""
def corr(x,y):
    a=statistics.mean(x); b=statistics.mean(y)
    dx=[v-a for v in x];dy=[v-b for v in y]
    d=math.sqrt(sum(v*v for v in dx)*sum(v*v for v in dy))
    return sum(v*w for v,w in zip(dx,dy))/d if d else None

def analyze_skew(spec):
    directory=Path(spec['directory'])
    summary=json.loads((directory/'summary.json').read_text())
    receipt=json.loads((directory.parents[3]/'receipt.json').read_text())
    assert receipt['revision']==spec['revision'] and receipt['exit_code']==0 and receipt['state']=='EXITED'
    assert summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
    rows=[];models=[]; hashes={}
    for r in range(4):
        f=directory/f'rank{r}.timings.jsonl'; content=f.read_bytes()
        hashes[f.name]=hashlib.sha256(content).hexdigest()
        row=[json.loads(v) for v in content.splitlines()]
        f=directory/f'rank{r}.timings.jsonl.clock.json'; content=f.read_bytes()
        hashes[f.name]=hashlib.sha256(content).hexdigest()
        model=json.loads(content)
        assert len(row)==60 and [v['round'] for v in row]==list(range(60))
        assert model['state']==2 and model['rank']==r and model['frequency']==1000000000
        for v in row:
            assert v['tokens_per_wqe']==spec['group'] and v['shared_jetty'] and len(v['doorbells'])==len(v['cores'])==48
            assert v['drain_end']==max(e for b,e in v['cores'])
            assert v['issue_begin']==min(b for b,e in v['cores'])
            assert all(v['clock_deadline']<=b<db<e for (b,e),db in zip(v['cores'],v['doorbells']))
        rows.append(row);models.append(model)
    fields=['first_db_offset_us','last_db_offset_us','end_offset_us','local_db_to_end_us',
            'first_issue_after_local_deadline_us','first_db_after_local_deadline_us']
    data=[{k:[] for k in fields} for r in range(4)]
    last_started=[0]*4; last_ended=[0]*4; skews=[]; spans=[]
    with decimal.localcontext() as ctx:
        ctx.prec=40
        for i in range(10,60):
            assert len({rows[r][i]['clock_target'] for r in range(4)})==1
            first=[correct(models[r],min(rows[r][i]['doorbells'])) for r in range(4)]
            last=[correct(models[r],max(rows[r][i]['doorbells'])) for r in range(4)]
            end=[correct(models[r],rows[r][i]['drain_end']) for r in range(4)]
            origin=min(first)
            duration=max(end)-origin
            skews.append(float(max(first)-origin)/1000);spans.append(float(duration)/1000)
            for r in range(4):
                if first[r]==max(first):last_started[r]+=1
                if end[r]==max(end):last_ended[r]+=1
                row=rows[r][i]
                vs=[float(first[r]-origin)/1000,float(last[r]-origin)/1000,float(end[r]-origin)/1000,
                    (row['drain_end']-min(row['doorbells']))/1000,
                    (row['issue_begin']-row['clock_deadline'])/1000,
                    (min(row['doorbells'])-row['clock_deadline'])/1000]
                for k,v in zip(fields,vs):data[r][k].append(v)
    assert math.isclose(statistics.mean(spans),spec['system_mean_us'],rel_tol=1e-11)
    for name,digest in hashes.items():assert hashlib.sha256((directory/name).read_bytes()).hexdigest()==digest
    return dict(spec,system_first_db_skew_us=stats(skews),
                last_started_counts=last_started,last_ended_counts=last_ended,
                per_rank=[dict(rank=r,device=[0,4,8,12][r],**{k:stats(v) for k,v in data[r].items()},
                    correlation_first_db_with_end=corr(data[r]['first_db_offset_us'],data[r]['end_offset_us']))
                    for r in range(4)])

def main_skew():
    data=dict(read_only=True,metric='rank_start_vs_completion_skew',cases=[analyze_skew(s) for s in SPECS],
              fields='offsets use calibrated per-round system earliest doorbell as origin; local deadline differences use local 1GHz ticks',
              tie_policy='counts include all exact ties')
    def rounded(v):
        if isinstance(v,float):return round(v,6)
        if isinstance(v,list):return [rounded(x) for x in v]
        if isinstance(v,dict):return {k:rounded(x) for k,x in v.items()}
        return v
    txt=json.dumps(rounded(data),separators=(',',':'))
    assert len(txt.encode())<16000
    print(txt)

if __name__=='__main__':main_skew()
