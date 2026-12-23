import math,statistics,csv,hashlib
from decimal import Decimal
def describe(a):
    assert len(a)>=2 and all(math.isfinite(t) for t in a)
    m=statistics.mean(a);s=statistics.stdev(a)
    return dict(n=len(a),mean=m,median=statistics.median(a),min=min(a),max=max(a),
        p95=statistics.quantiles(a,n=100,method='inclusive')[94],sd=s,ddof=1,cv=s/m if m else None)
def analyze(out):
    files=list((out/'profiler').glob('*/ASCEND_PROFILER_OUTPUT/kernel_details.csv'))
    assert len(files)==1
    file=files[0]
    with file.open(encoding='utf-8-sig') as stream:rows=list(csv.DictReader(stream))
    name='megamoe_pooled_wgs_stage2'
    def key(row):return Decimal(row['Start Time(us)'].strip())
    def kind(row):
        t=(row.get('Task Type') or row.get('Type') or '').strip()
        if 'AIV_METADATA' in (t,row.get('Accelerator Core')):return 'AIV_METADATA'
        return t if t and t!=row['Name'] else 'UNSPECIFIED'
    exps=[x for x in rows if 'exp' in x['Name'].lower() and kind(x)!='AIV_METADATA']
    assert len(exps)==20,len(exps)
    groups={}
    for row in rows:
        if row['Name']==name:groups.setdefault(kind(row),[]).append(row)
    metadata=groups.pop('AIV_METADATA',[])
    assert groups
    details=[];samples=[]
    for task,records in groups.items():
        assert len(records)==30,len(records)
        records.sort(key=key)
        end=lambda x:key(x)+Decimal(x['Duration(us)'].strip())
        assert max(map(end,exps))<=key(records[0])+1
        keep=records[5:]
        d=[float(r['Duration(us)']) for r in records]
        w=[(r.get('Wait Time(us)') or '').strip() for r in records]
        assert all(t>0 and math.isfinite(t) for t in d)
        gaps=[float(key(y)-end(x)) for x,y in zip(keep,keep[1:])]
        details.append(dict(name=name,task_type=task,core=sorted(set(r.get('Accelerator Core','') for r in records)),
            raw_calls=len(records),duration_us=describe(d[5:]),formal_durations_us=d[5:],
            wait_us=describe([float(x) for x in w[5:]]) if all(t not in ('','N/A','NA','-') for t in w[5:]) else None,
            formal_gap_us=describe(gaps)))
        for i,r in enumerate(records):samples.append([name,task,i+1,i>=5,str(key(r)),d[i],w[i]])
    sample=out/'kernel-samples.csv'
    with sample.open('w') as stream:
        writer=csv.writer(stream);writer.writerow(['name','type','call','retained','start_us','duration_us','wait_us']);writer.writerows(samples)
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    return dict(status='PASS',kernel_details=details,metadata_records=len(metadata),exp_records=len(exps),
        raw_file=str(file.relative_to(out)),raw_sha256=digest(file),sample_sha256=digest(sample))
