"""Exact all-rank configuration/route byte checks for the independent W1 driver."""
import re,statistics,math

def effective(token):
    if token=='unset':return [768]*4
    values=token.split(':')
    assert len(values)==4 and all(re.fullmatch('[0-9]+',v) for v in values)
    values=list(map(int,values));assert all(1<=v<=1023 for v in values)
    return values

def canonical(token):return 'unset' if token=='unset' else ':'.join(map(str,effective(token)))

def planned_bytes(token):
    weights=effective(token)
    primary=sum(n*w for n,w in zip([9,16,16,15],weights))*16384
    return primary,56*16777216-primary

def verify_group_records(text,case):
    initial=canonical(case.get('group_plan','unset'))
    expected_groups={(r,'initial',initial,':'.join(map(str,effective(initial)))) for r in range(64)}
    if case.get('invalid_groups'):
        expected_groups|={(r,'reject-restored',initial,':'.join(map(str,effective(initial)))) for r in range(64)}
        rejects=re.findall(r'REJECT rank=(\d+) case=(\d+) code=(-?\d+)',text)
        if len(rejects)!=448 or {(int(r),int(i),int(code)) for r,i,code in rejects}!={(r,i,-3) for r in range(64) for i in range(7)}:return False
    if case.get('mode','perf')=='perf':
        plans=case['scan_plan'].split(';');expected=set()
        for index,plan in enumerate(plans):
            label,window,first,gap,ratio,token=plan.split(',');token=canonical(token)
            if window!='1' or ratio!='768' or int(first)<=0 or int(gap)<=0:return False
            weights=':'.join(map(str,effective(token)));primary,secondary=planned_bytes(token)
            expected|={(r,index,label,1,int(first),int(gap),768,token,weights,primary,secondary,117440512) for r in range(64)}
            expected_groups|={(r,'config-'+str(index),token,weights) for r in range(64)}
        rows=re.findall(r'CONFIG_START rank=(\d+) index=(\d+) label=(\S+) send_window=(\d+) first_us=(\d+) gap_us=(\d+) primary_1024=(\d+) group_primary_1024=(\S+) effective=(\S+) planned_cross_primary_bytes=(\d+) planned_cross_secondary_bytes=(\d+) planned_intranode_primary_bytes=(\d+)',text)
        actual={(int(r),int(i),label,int(w),int(f),int(g),int(p),token,weights,int(pb),int(sb),int(ib)) for r,i,label,w,f,g,p,token,weights,pb,sb,ib in rows}
        if len(rows)!=len(expected) or actual!=expected:return False
        deferred=re.findall(r'INITIAL_PACING rank=(\d+) batch=(\d+) wall_us=[\d.e+\-]+ deferred=1',text)
        count=len(plans)*case.get('batches',7)
        if len(deferred)!=64*count or {(int(r),int(b)) for r,b in deferred}!={(r,b) for r in range(64) for b in range(count)}:return False
    groups=re.findall(r'GROUP_CONFIG rank=(\d+) state=(\S+) group_primary_1024=(\S+) effective=(\S+)',text)
    return len(groups)==len(expected_groups) and {(int(r),state,token,weights) for r,state,token,weights in groups}==expected_groups

def instability_rows(summary):
    rows=[]
    for item in summary['timing']:
        fields=item['plan'].split(',');period=int(fields[2])+3*int(fields[3]);tolerance=max(50,period*.02)
        wall=item['max_rank_wall_us'];assert wall and all(math.isfinite(w) and w>0 for w in wall)
        token=canonical(fields[5]);primary,secondary=planned_bytes(token)
        rows.append(dict(plan=item['plan'],group_primary_1024=token,effective=effective(token),period_us=period,tolerance_us=tolerance,slow_batches=sum(w>period+tolerance for w in wall),total_batches=len(wall),median_wall_us=statistics.median(wall),max_wall_us=max(wall),planned_cross_primary_bytes=primary,planned_cross_secondary_bytes=secondary))
    return rows
