"""Bounded follow-up selection and bidirectional period summaries from saved OFF batches."""
import statistics
from group_route_audit import instability_rows

UNIFORM='768:768:768:768'
POINTS=[(900,1600),(875,1575),(850,1550),(825,1525),(800,1500),(800,1475),(800,1450)]

def followup_plan(prior):
    rows=instability_rows(prior)
    assert len(rows)==20 and all(row['period_us']==5150 and row['total_batches']==2 for row in rows)
    repeatable=[row for row in rows if row['slow_batches']==0]
    if repeatable:
        best=min(repeatable,key=lambda row:(row['max_wall_us'],row['median_wall_us']))
        fields=best['plan'].split(',');first,gap=int(fields[2]),int(fields[3]);token=fields[5]
        plans=[f'confirm-{i},1,{first},{gap},768,{token}' for i in range(3)]
        return dict(mode='confirm_screened_P5150_point',selected_from_plan=best['plan'],reason='A two-batch screen passed the declared threshold; verify consecutive longer batches before selecting it.',scan_plan=';'.join(plans),batches=4,iterations=50)
    plans=[]
    for direction,points in [('down',POINTS),('up',list(reversed(POINTS)))]:
        for first,gap in points:
            period=first+3*gap
            plans.append(f'{direction}-p{period},1,{first},{gap},768,{UNIFORM}')
    return dict(mode='bidirectional_period_boundary',reason='No P5150 state had both short batches within threshold; use uniform weights and shrink then reverse.',scan_plan=';'.join(plans),batches=4,iterations=50)

def boundary_summary(summary,mode):
    states=instability_rows(summary)
    if mode!='bidirectional_period_boundary':
        return dict(mode=mode,states=states,note='Longer same-configuration confirmation after a fresh MPI/comm; no population stability claim.')
    grouped={}
    for item,state in zip(summary['timing'],states):
        direction=state['plan'].split(',')[0].split('-')[0]
        assert direction in ['down','up'] and state['group_primary_1024']==UNIFORM and state['total_batches']==4
        group=grouped.setdefault(state['period_us'],{})
        assert direction not in group
        group[direction]=dict(wall_us=item['max_rank_wall_us'],slow_batches=state['slow_batches'],total_batches=4)
    assert set(grouped)=={first+3*gap for first,gap in POINTS}
    points=[]
    for period,directions in sorted(grouped.items(),reverse=True):
        assert set(directions)=={'down','up'}
        wall=directions['down']['wall_us']+directions['up']['wall_us']
        slow=sum(v['slow_batches'] for v in directions.values())
        points.append(dict(period_us=period,tolerance_us=max(50,.02*period),directions=directions,slow_batches=slow,total_batches=8,median_wall_us=statistics.median(wall),max_wall_us=max(wall),all_observed_batches_within_threshold=slow==0))
    prefix=[]
    for point in points:
        if not point['all_observed_batches_within_threshold']:break
        prefix.append(point['period_us'])
    return dict(mode=mode,points=points,contiguous_observed_pass_prefix_from_P5700=prefix,tightest_in_that_prefix_us=min(prefix) if prefix else None,note='Eight observed batches per period, four per direction. A zero slow count is limited to these samples. No monotonic boundary is inferred when P5700 itself is unstable; retain directional and order effects.')
