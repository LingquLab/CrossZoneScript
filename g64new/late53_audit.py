"""Validate all-rank common budgets, same-generation conversion and free-mode probes."""
import re,math
from decimal import Decimal,localcontext
from group_route_audit import verify_group_records,instability_rows

UNIFORM='768:768:768:768'
ALLOWED={'unset','0','100','200','400'}

def strip_case(case):
    base=dict(case)
    base['invalid_groups']=bool(case.get('invalid_catchup'))
    if 'scan_plan' in case:
        plans=[]
        for item in case['scan_plan'].split(';'):
            fields=item.split(',');assert len(fields)==7 and fields[5]==UNIFORM and fields[6] in ALLOWED
            plans.append(','.join(fields[:6]))
        base['scan_plan']=';'.join(plans)
    return base

def verify_late_records(text,case):
    try:return _verify_late_records(text,case)
    except (AssertionError,ValueError,KeyError,ArithmeticError):return False

def _verify_late_records(text,case):
    assert case['group_plan']==UNIFORM
    assert verify_group_records(text,strip_case(case))
    if case.get('mode','perf')=='perf':
        schedule_count=len(case['scan_plan'].split(';'))*case.get('batches',7)
    elif case.get('gap_us') and not case.get('invalid_catchup'):
        schedule_count=(case.get('rounds',12)+case.get('window',4)-1)//case.get('window',4)
    else:schedule_count=0
    schedules={r:[] for r in range(64)}
    raw_schedules=re.findall(r'CLOCK_SCHEDULE rank=(\d+) reference_target=(\d+) base=(\d+) gap=(\d+) first_gap=(\d+) period=(\d+)',text)
    assert len(raw_schedules)==64*schedule_count
    for r,target,base,gap,first,period in raw_schedules:
        assert int(base)>0 and int(gap)>0 and int(first)>0 and int(period)==int(first)+3*int(gap)
        schedules[int(r)].append(int(target))
    assert all(len(values)==schedule_count for values in schedules.values())
    assert all(all(a<b for a,b in zip(values,values[1:])) for values in schedules.values())
    assert all(len({schedules[r][batch] for r in range(64)})==1 for batch in range(schedule_count))
    models={r:[] for r in range(64)}
    for r,rate,hz,rms,se in re.findall(r'CLOCK_MODEL rank=(\d+) anchor=\S+ offset=\S+ rate=(\S+) frequency=(\d+) rms=(\S+) rate_se=(\S+)',text):
        models[int(r)].append((float(rate),int(hz),float(rms),float(se)))
    budget_rows=re.findall(r'CATCHUP_CONFIG rank=(\d+) state=(\S+) requested_us=(\S+) local_cycles=(\S+) reference_equivalent_us=(\S+) frequency=(\d+) rate=(\S+) generation=(\d+) rms_cycles=(\S+) rate_se=(\S+)',text)
    expected={};expected_free={};expected_raw={};native={}
    if case.get('mode','perf')=='perf':
        plans=[p.split(',') for p in case['scan_plan'].split(';')]
        for r in range(64):
            expected_free[r,'prewarm']='unset'
            for i,fields in enumerate(plans):expected[r,'config-'+str(i)]=fields[6]
    elif case.get('invalid_catchup'):
        for r in range(64):
            for i,c in [(1000000,'0'),(1000001,'16777214')]:
                expected_raw[r,'reject-valid-'+str(i)]=c;expected_free[r,'reject-valid-'+str(i)]=c
    elif 'catchup_raw_cycles' in case:
        assert not case.get('gap_us') and case.get('catchup_us','unset')=='unset'
        for r in range(64):
            c=str(case['catchup_raw_cycles']);expected_raw[r,'check']=c;expected_free[r,'check']=c;expected_free[r,'check-probe']=c
    else:
        for r in range(64):
            expected[r,'check']=str(case.get('catchup_us','unset'))
    assert len(budget_rows)==len(expected)
    seen=set();gens={}
    for r,state,token,c,e,hz,rate,g,rms,se in budget_rows:
        r=int(r);key=(r,state);assert key not in seen and token==expected[key] and token in ALLOWED;seen.add(key)
        hz=int(hz);rate=float(rate);g=int(g);e=float(e);rms=float(rms);se=float(se)
        assert all(math.isfinite(x) for x in [rate,e,rms,se]) and rms>=0 and se>=0
        if g:
            assert 1<=g<=len(models[r]) and (rate,hz,rms,se)==models[r][g-1]
        else:assert (hz,rate,rms,se)==(0,0,0,0)
        if token=='unset':assert c=='unset' and e==0
        else:
            c_int=int(c);assert 0<=c_int<=16777214
            if token=='0':assert c_int==0 and e==0
            else:
                assert g>0 and hz>0 and 1+rate>0
                with localcontext() as ctx:
                    ctx.prec=60;factor=Decimal(1)+Decimal.from_float(rate)
                    local=Decimal(token)*hz/(Decimal(1000000)*factor)
                    distance=local-c_int
                    assert Decimal('-0.00000001')<=distance<=Decimal('1.00000001')
                    equivalent=Decimal(c_int)*factor*1000000/hz
                    assert abs(float(equivalent)-e)<1e-8
        native[key]=c;gens[key]=g
    assert seen==set(expected)
    if case.get('mode','perf')=='perf':
        starts=re.findall(r'CONFIG_START rank=(\d+) index=(\d+)[^\n]* calibration_generation=(\d+)[^\n]* catchup_us=(\S+) catchup_cycles=(\S+)',text)
        assert len(starts)==64*len(plans)
        for r,i,g,token,c in starts:
            r=int(r);i=int(i);key=(r,'config-'+str(i))
            assert token==expected[key] and c==native[key] and int(g)==gens[key]
            for b in range(i*case.get('batches',7),(i+1)*case.get('batches',7)):expected_free[r,'post-'+str(b)]=c
    elif not case.get('invalid_catchup') and 'catchup_raw_cycles' not in case:
        for r in range(64):
            expected_free[r,'check-probe']=native[r,'check']
            if not case.get('gap_us'):expected_free[r,'check']=native[r,'check']
    raw_rows=re.findall(r'CATCHUP_RAW rank=(\d+) state=(\S+) local_cycles=(\d+)',text)
    assert len(raw_rows)==len(expected_raw) and {(int(r),state):c for r,state,c in raw_rows}==expected_raw
    free_rows=re.findall(r'CATCHUP_FREE rank=(\d+) state=(\S+) native_cycles=(\S+) base_gap_cleared=1',text)
    assert len(free_rows)==len(expected_free) and {(int(r),state):c for r,state,c in free_rows}==expected_free
    return True

def late_instability(summary):
    base=dict(summary);base['timing']=[dict(item,plan=','.join(item['plan'].split(',')[:6])) for item in summary['timing']]
    rows=instability_rows(base)
    for row,item in zip(rows,summary['timing']):
        row['plan']=item['plan'];row['catchup_us']=item['plan'].split(',')[6]
    return rows

def verify_completed_logs(text,case):
    from collections import Counter
    if not verify_late_records(text,case):return False
    if re.search(r'FAIL |MISMATCH|A5 Grouped error|cleanup incomplete|timed? ?out',text,re.I):return False
    mode=case.get('mode','perf')
    if Counter(re.findall(r'PASS rank=(\d+) backend=tilexr mode='+mode,text))!=Counter(map(str,range(64))):return False
    if Counter(re.findall(r'RUNNER_EXIT rank=(\d+) code=0',text))!=Counter(map(str,range(64))):return False
    checks=Counter((int(r),int(i)) for r,i in re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=1073741824 errors=0',text))
    if mode=='check':
        iterations=[1000000,1000001] if case.get('invalid_catchup') else [*range(case.get('rounds',12)),1000000]
    else:
        count=len(case['scan_plan'].split(';'))*case.get('batches',7)
        iterations=[0,1000000,*range(count),*range(1000,1000+count)]
        rows=re.findall(r'SAMPLE rank=(\d+) backend=tilexr batch=(\d+) event_us=(\S+) wall_us=(\S+)',text)
        if Counter((int(r),int(b)) for r,b,_,_ in rows)!=Counter((r,b) for r in range(64) for b in range(count)):return False
        if not all(math.isfinite(float(e)) and float(e)>0 and math.isfinite(float(w)) and float(w)>0 for r,b,e,w in rows):return False
    return checks==Counter((r,i) for r in range(64) for i in iterations)
