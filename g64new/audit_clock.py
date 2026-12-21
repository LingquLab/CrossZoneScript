"""Green-local audit only: models, shared epochs and rank timing distributions."""
from settings import load_request,evidence_dir
import json,re,statistics
from decimal import Decimal, getcontext
getcontext().prec=40
args,config=load_request();e=evidence_dir(config)

def quant(values):
    values=sorted(values)
    return dict(min=min(values),median=statistics.median(values),p95=values[min(len(values)-1,int(.95*len(values)))],max=max(values))

for label in args.get('audit_labels',[]):
    assert re.fullmatch('[A-Za-z0-9_.-]+',label)
    path=e/'cases'/label
    rows=[];models=[];samples={};initial={};configs=[]
    for log in sorted(path.glob('rank*.log')):
        rank=int(re.fullmatch(r'rank(\d+)\.log',log.name).group(1));model=None;ordinal=0
        for line in log.read_text().splitlines():
            if line.startswith('CLOCK_MODEL '):
                model=dict(re.findall(r'(\w+)=([^ ]+)',line));models.append(model)
            if line.startswith('CLOCK_SCHEDULE '):
                assert model is not None
                fields=dict(re.findall(r'(\w+)=([^ ]+)',line))
                anchor=Decimal(model['anchor']);rate=Decimal(model['rate']);offset=Decimal(model['offset']);freq=Decimal(model['frequency'])
                base=Decimal(fields['base']);target=Decimal(fields['reference_target'])
                corrected=anchor+offset+(base-anchor)*(1+rate)
                first=int(fields['first_gap']);gap=int(fields['gap']);period=int(fields['period'])
                assert period==(first or gap)+3*gap
                rows.append(dict(rank=rank,batch=ordinal,reference_target=int(target),corrected_error_ns=float((corrected-target)*Decimal(10**9)/freq),first_ns=float(Decimal(first)*(1+rate)*Decimal(10**9)/freq),gap_ns=float(Decimal(gap)*(1+rate)*Decimal(10**9)/freq),period_ns=float(Decimal(period)*(1+rate)*Decimal(10**9)/freq)))
                ordinal+=1
            m=re.match(r'SAMPLE rank=(\d+) backend=\w+ batch=(\d+) event_us=([\d.e+\-]+) wall_us=([\d.e+\-]+)',line)
            if m:samples.setdefault(int(m[2]),[]).append((rank,float(m[3]),float(m[4])))
            m=re.match(r'INITIAL_PACING rank=\d+ batch=(\d+) wall_us=([\d.e+\-]+)',line)
            if m:initial.setdefault(int(m[1]),[]).append(float(m[2]))
            if line.startswith('CONFIG_START '):configs.append(dict(re.findall(r'(\w+)=([^ ]+)',line)))
    batches=[]
    for batch,values in sorted(samples.items()):
        assert len(values)==64 and len({r for r,ev,w in values})==64
        summary=dict(batch=batch,wall_us=quant([w for r,ev,w in values]),wall_minus_acl_us=quant([w-ev for r,ev,w in values]),max_wall_ranks=[r for r,ev,w in values if w>=max(v[2] for v in values)-1])
        epochs=[r for r in rows if r['batch']==batch]
        if epochs:
            assert len(epochs)==64 and len({r['reference_target'] for r in epochs})==1
            summary.update(inverse_B_error_ns=quant([r['corrected_error_ns'] for r in epochs]),period_ns=quant([r['period_ns'] for r in epochs]),first_ns=quant([r['first_ns'] for r in epochs]),gap_ns=quant([r['gap_ns'] for r in epochs]))
        if batch in initial:summary['initial_pacing_wall_us']=quant(initial[batch])
        batches.append(summary)
    result=dict(label=label,models=len(models),schedules=len(rows),model_max_rms_cycles=max((float(m['rms']) for m in models),default=None),model_max_rate_se=max((float(m['rate_se']) for m in models),default=None),max_reported_age_s=max((float(c['oldest_model_age_s']) for c in configs),default=None),batches=batches,limitations='Existing OFF logs have no actual send/CQ/Ready timestamps or per-round enqueue/event samples; cannot infer t0-B, G3 margin, actual first enqueue or within-batch drift from these logs.')
    (e/(label+'-clock-audit.json')).write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
