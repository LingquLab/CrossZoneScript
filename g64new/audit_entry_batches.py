"""Read retained entry records only: per-batch within-rank bounds and Host shares."""
from settings import load_request,evidence_dir
import json,math,re,hashlib
args,config=load_request();e=evidence_dir(config)
def q(v):
    v=sorted(v);assert v and all(math.isfinite(x) for x in v)
    def at(p):
        x=p*(len(v)-1);i=int(x);return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(x-i)
    return dict(min=v[0],median=at(.5),p95=at(.95),max=v[-1])
for label in args['labels']:
    assert re.fullmatch('[A-Za-z0-9_.-]+',label)
    summary=json.loads((e/'cases'/(label+'-summary.json')).read_text());assert summary['status']=='PASS'
    case=summary['case'];plans=case['scan_plan'].split(';');batches=case['batches'];count=batches*len(plans)
    source=e/(label+'-entry-rows.json');rows=json.loads(source.read_text());assert len(rows)==64*count
    assert {(r['rank'],r['batch']) for r in rows}=={(r,b) for r in range(64) for b in range(count)}
    raw={};models={}
    for rank in range(64):
        for line in (e/'cases'/label/('rank'+str(rank)+'.log')).read_text().splitlines():
            if line.startswith(('ENTRY ','ENTRY_MODEL ')):
                kind=line.split()[0];fields=dict(x.split('=',1) for x in line.split()[1:]);key=(int(fields['rank']),int(fields['batch']))
                table=raw if kind=='ENTRY' else models;assert key not in table;table[key]=fields
    assert set(raw)==set(models)=={(r,b) for r in range(64) for b in range(count)}
    output=[];paired=[]
    components=['check_us','allreduce_us','printing_and_initial1_us','endl_to_t0_us','t0_to_launch_us']
    for b in range(count):
        plan=plans[b//batches];f=plan.split(',');period=int(f[2])+3*int(f[3]);subset=[r for r in rows if r['batch']==b]
        metrics={key:q([r[key] for r in subset]) for key in components+['H_us','launch_call_us']}
        for r in subset:
            assert abs(sum(r[key] for key in components)-r['H_us'])<1e-6
        metrics['allreduce_fraction_of_H']=q([r['allreduce_us']/r['H_us'] for r in subset])
        record=dict(batch=b,plan=plan,ranks=64,max_rank_wall_us=summary['timing'][b//batches]['max_rank_wall_us'][b%batches],metrics=metrics)
        if subset[0]['device_markers']:
            marked=[]
            for r in subset:
                key=(r['rank'],b);stamp=raw[key];model=models[key];freq=int(stamp['frequency'])
                assert int(model['frequency'])==freq and freq>0
                local=[int(stamp['d'+str(j)+'_local']) for j in range(3)]
                # Exact Q32-vs-Host quantization allowance, not a calibration/error epsilon.
                q32=max(1.5+abs(t-int(model['local_anchor']))/2**33 for t in local)*1e6/freq
                x=dict(rank=r['rank'],batch=b,
                    d0_minus_T_us=r['d0_minus_T_us'],d1_minus_T_us=r['d1_minus_T_us'],d2_minus_T_us=r['d2_minus_T_us'],
                    d1_minus_d0_us=r['d1_minus_d0_us'],
                    device_gap_minus_H_us=r['d1_minus_d0_us']-r['H_us'],
                    first_launch_bracket_excess_over_P_us=r['d2_minus_T_us']-r['d1_minus_T_us']-period,
                    first_completion_upper_minus_next_G0_us=r['d2_minus_T_us']-period,
                    q32_quantization_allowance_us=q32,
                    estimated_H_strengthening_us=r['estimated_max_d1_d0_plus_H_minus_T_us']-r['d1_minus_T_us'])
                paired.append(x);marked.append(x)
            for name in marked[0]:
                if name.endswith('_us'):metrics[name]=q([r[name] for r in marked])
            record['observed_straddle_count']=sum(r['observed_straddle'] for r in subset)
            record['observed_straddle_with_10us_clearance_count']=sum(r['d0_minus_T_us']<=-10 and r['d1_minus_T_us']>=10 for r in subset)
            record['largest_device_gap_rank']=max(marked,key=lambda x:x['d1_minus_d0_us'])
        output.append(record)
    result=dict(label=label,entry_rows_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),batches=output,
        scope='Read-only retained evidence, no SSH/device work. Every difference, ratio, bracket and H decomposition is formed within rank and batch before quantiles. Batch samples remain separate. Q32 quantization is not total clock-model error; calibration/Host-reference epsilon remains unavailable. D2-derived completion values are upper bounds, never proof of actual completion lateness or actual first-send timing. Marker perturbation is not excluded by this small sequential sample.')
    (e/(label+'-entry-batches.json')).write_text(json.dumps(result,indent=2))
    (e/(label+'-entry-paired-derived.json')).write_text(json.dumps(paired,indent=2))
    print(json.dumps(result),flush=True)
    # Retained capability help only. Do not query or zero any device counters.
    help_file=e/'hccn-get-help.out'
    if help_file.exists():
        text=help_file.read_text(errors='replace');keywords=('stat','counter','byte','port','device','mac','bandwidth','traffic','tx','rx')
        selected=[line.strip()[:180] for line in text.splitlines() if any(word in line.lower() for word in keywords)]
        print(json.dumps(dict(retained_hccn_help_bytes=help_file.stat().st_size,matching_help_lines=selected[:28],scope='retained help only; no established port mapping, byte units or traffic attribution')),flush=True)
