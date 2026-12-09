"""Select bounded status fields; keep full receipts on the green host."""
def summarize(state, process_exists=None):
    rows=[]
    for name,result in state.get('results',{}).items():
        rows.append(dict(case=name,mean_us=round(result['slow_mean_us'],5),
                         med_us=round(result['med_mean_us'],5),p99_us=round(result['slow_p99_us'],5),
                         ok=state.get('correctness',{}).get(name,{}).get('status')))
    active=state.get('active')
    if active:
        active={key:active.get(key) for key in ('version','pid')}
        if process_exists is not None:active['process_exists']=process_exists
    failed=[]
    for name,run in state.get('runs',{}).items():
        if run.get('exit_code')!=0:
            failed.append(dict(case=name,status=run.get('status'),exit_code=run.get('exit_code'),
                               error=(run.get('first_errors') or [''])[0][:240]))
    return dict(status=state.get('status'),host=state.get('host'),phase=state.get('phase'),
                completed=len(rows),planned=len(state.get('requested_cases',[])),active=active,
                results=rows,failures=failed)
