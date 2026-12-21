"""Retained phase controls: keep batches separate and identify actual late ranks."""
from settings import load_request,evidence_dir
import json,re,math,hashlib
args,config=load_request();e=evidence_dir(config)
def stats(values):
    v=sorted(values);assert v and all(math.isfinite(x) for x in v)
    def at(p):
        x=(len(v)-1)*p;i=int(x);return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(x-i)
    return dict(min=v[0],median=at(.5),p95=at(.95),max=v[-1])
for label in args['labels']:
    assert re.fullmatch('[A-Za-z0-9_.-]+',label)
    summary=json.loads((e/'cases'/(label+'-summary.json')).read_text());assert summary['status']=='PASS'
    case=summary['case'];plans=case['scan_plan'].split(';');batch_count=len(plans)*case['batches']
    source=e/(label+'-phase-rows.json');rows=json.loads(source.read_text());assert len(rows)==64*batch_count
    expected={(r,b) for r in range(64) for b in range(batch_count)}
    assert {(r['rank'],r['batch']) for r in rows}==expected
    samples={};raw={};phase={}
    for rank in range(64):
        for line in (e/'cases'/label/('rank'+str(rank)+'.log')).read_text().splitlines():
            if line.startswith(('ENTRY ','PHASE ','SAMPLE ')):
                kind=line.split()[0];f=dict(x.split('=',1) for x in line.split()[1:]);key=(int(f['rank']),int(f['batch']))
                assert key[0]==rank
                table={'ENTRY':raw,'PHASE':phase,'SAMPLE':samples}[kind];assert key not in table;table[key]=f
    assert set(raw)==set(phase)==set(samples)==expected
    output=[];exceptions=[]
    host_names=['check_us','allreduce_us','printing_and_initial1_us','endl_to_t0_us','t0_to_launch_us','H_us','rebase_us']
    for b in range(batch_count):
        plan=plans[b//case['batches']];subset=[r for r in rows if r['batch']==b]
        walls={r:float(samples[r,b]['wall_us']) for r in range(64)};wall=max(walls.values())
        assert abs(wall-summary['timing'][b//case['batches']]['max_rank_wall_us'][b%case['batches']])<1e-8
        metrics={name:stats([r[name] for r in subset]) for name in host_names}
        def detail(row):
            rank=row['rank'];d=dict(rank=rank,batch=b,wall_us=walls[rank],**{name:row[name] for name in host_names})
            if row['device_markers']:
                for name in ['d0_minus_T_us','d1_minus_T_us','d1_minus_phase_target_us','d2_minus_phase_target_us']:
                    d[name]=row[name]
            return d
        record=dict(batch=b,plan=plan,max_rank_wall_us=wall,max_wall_rank=max(walls,key=walls.get),
            metrics=metrics,largest_H_rank=detail(max(subset,key=lambda r:r['H_us'])))
        if subset[0]['device_markers']:
            for name in ['d0_minus_T_us','d1_minus_T_us','d1_minus_phase_target_us','d2_minus_phase_target_us']:
                metrics[name]=stats([r[name] for r in subset])
            late=[r for r in subset if r['d1_minus_phase_target_us']>0]
            record['d1_after_target_count']=len(late)
            record['d1_after_target_by_at_least_10us_count']=sum(r['d1_minus_phase_target_us']>=10 for r in subset)
            record['largest_D1_rank']=detail(max(subset,key=lambda r:r['d1_minus_phase_target_us']))
            if int(plan.split(',')[7])==650:
                record['late_rank_details']=[detail(r) for r in sorted(late,key=lambda r:-r['d1_minus_phase_target_us'])]
                exceptions.extend(record['late_rank_details'])
            period=int(plan.split(',')[2])+3*int(plan.split(',')[3])
            metrics['first_bracket_excess_over_P_us']=stats([r['d2_minus_phase_target_us']-r['d1_minus_phase_target_us']-period for r in subset])
            metrics['completion_upper_minus_next_G0_us']=stats([r['d2_minus_phase_target_us']-period for r in subset])
        output.append(record)
    result=dict(label=label,phase_rows_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),batches=output,delta650_late_details=exceptions,
        scope='Read-only saved logs, no SSH or NPU work. Every subtraction is within rank/batch. The late entry count is a D1 lower-bound observation; absence of D1 lateness does not prove actual send punctuality. D2 remains a completion upper bound. All raw wall includes phase costs and waits without Delta correction; two batches per state do not establish causality or population rates.')
    (e/(label+'-phase-batches.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
