"""Within-rank original/Delta0/Delta650 phase controls; all costs stay in raw wall."""
from connection import args,config,evidence,cloud,shared
from settings import evidence_dir
from pathlib import Path
import json,math,statistics
e=evidence
def quantiles(values):
    v=sorted(values);assert v and all(math.isfinite(x) for x in v)
    def q(p):
        index=(len(v)-1)*p;low=int(index);high=min(low+1,len(v)-1)
        return v[low]+(v[high]-v[low])*(index-low)
    return dict(n=len(v),min=v[0],median=q(.5),p95=q(.95),max=v[-1])
for case in args['cases']:
    label=case['label'];summary=json.loads((e/'cases'/(label+'-summary.json')).read_text());assert summary['status']=='PASS'
    plans=case['scan_plan'].split(';');batches=case['batches'];count=batches*len(plans)
    rows={};models=set();phases={}
    for rank in range(64):
        for line in (e/'cases'/label/('rank'+str(rank)+'.log')).read_text().splitlines():
            if line.startswith('PHASE '):
                fields=dict(x.split('=',1) for x in line.split()[1:]);key=(int(fields['rank']),int(fields['batch']))
                assert key not in phases;phases[key]=fields
            if line.startswith('ENTRY_MODEL '):
                fields=dict(x.split('=',1) for x in line.split()[1:]);key=(int(fields['rank']),int(fields['batch']))
                assert key not in models;models.add(key)
            if not line.startswith('ENTRY '):continue
            fields=dict(x.split('=',1) for x in line.split()[1:]);r=int(fields['rank']);b=int(fields['batch']);key=(r,b)
            assert r==rank and 0<=b<count and key not in rows
            marked=int(fields['device_markers']);assert marked==int(plans[b//batches].split(',')[6])
            names=['sync_return_ns','check_return_ns','allreduce_return_ns','endl_return_ns','t0_ns','launch_before_ns','launch_after_ns']
            ns=[int(fields[n]) for n in names];assert ns==sorted(ns)
            row=dict(rank=r,batch=b,device_markers=marked)
            for name,left,right in [('check',0,1),('allreduce',1,2),('printing_and_initial1',2,3),('endl_to_t0',3,4),('t0_to_launch',4,5),('launch_call',5,6),('H',0,5)]:
                row[name+'_us']=(ns[right]-ns[left])/1000
            if marked:
                freq=int(fields['frequency']);target=int(fields['target_ref']);d=[int(fields['d'+str(j)+'_ref']) for j in range(3)]
                assert freq>0 and d==sorted(d)
                for j in range(3):row['d'+str(j)+'_minus_T_us']=(d[j]-target)*1e6/freq
                row['d1_minus_d0_us']=(d[1]-d[0])*1e6/freq
                row['observed_straddle']=d[0]<=target<d[1]
                # No epsilon bound has been established; this is NOT a certified lower bound.
                row['estimated_max_d1_d0_plus_H_minus_T_us']=max(row['d1_minus_T_us'],row['d0_minus_T_us']+row['H_us'])
                row['model_rms_cycles']=float(fields['model_rms_cycles']);row['model_rate_se']=float(fields['model_rate_se'])
            rows[key]=row
    expected={(r,b) for r in range(64) for b in range(count)};assert set(rows)==models==set(phases)==expected
    for key,row in rows.items():
        phase=phases[key];b=key[1];delta=int(phase['delta_us']);assert delta==int(plans[b//batches].split(',')[7])
        # Reference frequency is logged with every ENTRY_MODEL and ENTRY; all ranks
        # agreed on it before the batch. PHASE target delta is checked below using
        # exact integer microseconds from the retained original per-rank ENTRY.
        row['phase_delta_us']=delta
        row['rebase_us']=(int(phase['end_ns'])-int(phase['begin_ns']))/1000
        assert row['rebase_us']>=0 and int(phase['extra_alltoall'])==0 and int(phase['wall_delta_subtracted'])==0
        assert int(phase['local_iteration_reset'])==int(delta>=0)
        if delta>=0:assert int(phase['new_base'])>int(phase['old_base'])
        else:assert int(phase['new_base'])==int(phase['old_base'])
        if row['device_markers']:
            shift=max(delta,0)
            for j in range(3):row['d'+str(j)+'_minus_phase_target_us']=row['d'+str(j)+'_minus_T_us']-shift
            row['d1_observed_after_phase_target']=row['d1_minus_phase_target_us']>0
            row['phase_target_shift_us']=shift
    # Re-read only the compact retained fields to validate exact phase targets,
    # source timing placement and Q32 inversion error without another device run.
    for rank in range(64):
        for line in (e/'cases'/label/('rank'+str(rank)+'.log')).read_text().splitlines():
            if not line.startswith('ENTRY '):continue
            f=dict(x.split('=',1) for x in line.split()[1:]);key=(int(f['rank']),int(f['batch']));phase=phases[key];row=rows[key]
            freq=int(f['frequency']);assert freq>0 and freq%1000000==0
            assert int(f['target_ref'])==int(phase['original_target_ref'])
            assert int(phase['phase_target_ref'])-int(phase['original_target_ref'])==max(row['phase_delta_us'],0)*(freq//1000000)
            assert int(f['t0_ns'])<=int(phase['begin_ns'])<=int(phase['end_ns'])<=int(f['launch_before_ns'])
            if row['phase_delta_us']>=0:row['new_base_q32_error_us']=(int(phase['new_base_corrected_ref'])-int(phase['phase_target_ref']))*1e6/freq

    groups=[]
    for i,plan in enumerate(plans):
        subset=[rows[r,b] for r in range(64) for b in range(i*batches,(i+1)*batches)]
        metrics={k:quantiles([row[k] for row in subset]) for k in subset[0] if k.endswith('_us') or k.startswith('model_')}
        groups.append(dict(plan=plan,rank_batches=len(subset),observed_straddle_count=sum(row.get('observed_straddle',False) for row in subset),d1_after_phase_target_count=sum(row.get('d1_observed_after_phase_target',False) for row in subset),metrics=metrics,timing=summary['timing'][i]))
    result=dict(label=label,groups=groups,scope='Phase code -1 is original without reset, code 0 resets at the same nominal target; 650 shifts by 650us. Original/Delta0/Delta650 controls preserve original i0 and t0/t1. All computation/setenv and remaining wait are in unadjusted SAMPLE wall; Delta is never subtracted or added again. D1 before a new target does not establish actual first-send punctuality. Differences formed within each rank/batch before aggregation. D0 completion upper bound, D1 first-send lower bound, D2 loose upper bound; corrected model uncertainty retained. Observed straddles use fitted clock estimates; no certified model or Host/reference epsilon bound. D0+H/max expressions are estimates only. D1-D0 includes sync tail, Check, MPI, printing and marker overhead; D2 is not actual first send.')
    (e/(label+'-phase-rows.json')).write_text(json.dumps(list(rows.values()),indent=2))
    (e/(label+'-phase-analysis.json')).write_text(json.dumps(result,indent=2))
    payload=json.dumps(result,indent=2)
    saved=cloud(0,'cat > '+shared+'/summary/'+label+'-phase-analysis.json',payload.encode());assert saved.returncode==0
    print(json.dumps(result),flush=True)
