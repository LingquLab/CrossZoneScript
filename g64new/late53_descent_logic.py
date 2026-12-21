"""Fixed, bounded confirmation/descent decisions from observed batch counts."""
from late53_audit import UNIFORM,late_instability
POINTS=[(5575,865,1570),(5550,855,1565),(5525,845,1560)]

def case_for(stage,period,first,gap,tokens,batches,iterations):
    assert first+3*gap==period
    assert (period,first,gap) in [(5600,875,1575),*POINTS]
    assert all(token in ['unset','100','200'] for token in tokens)
    label=f'late53-w1-p{period}-{stage}02'
    plans=[f's{i}-c{token},1,{first},{gap},768,{UNIFORM},{token}' for i,token in enumerate(tokens)]
    return dict(label=label,driver='alltoall_late53-v1',mode='perf',send_window=1,primary_1024=768,group_plan=UNIFORM,batches=batches,iterations=iterations,scan_plan=';'.join(plans))

def metric_rows(summary):
    rows=late_instability(summary)
    assert rows and all(row['total_batches']==summary['case']['batches'] for row in rows)
    return rows

def budgets(rows):
    positive=[row for row in rows if row['catchup_us'] in ['100','200']]
    assert len(positive)==2 and {r['catchup_us'] for r in positive}=={'100','200'}
    return {row['catchup_us']:row for row in positive}

def both_zero(rows):return all(row['slow_batches']==0 for row in budgets(rows).values())
def both_all_slow(rows):return all(row['slow_batches']==row['total_batches'] for row in budgets(rows).values())

def numeric_line(stage,period,rows):
    metrics=[];unset_index=0
    for row in rows:
        token=row['catchup_us']
        if token=='unset':token='U'+str(unset_index);unset_index+=1
        metrics.append(f"{token}:{row['slow_batches']}/{row['total_batches']},{row['median_wall_us']:.1f}/{row['max_wall_us']:.1f}")
    return f'P{period} {stage} '+' '.join(metrics)
