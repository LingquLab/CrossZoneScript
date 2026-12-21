"""Fresh-comm reverse repeat, then at most three paired screening/cold-confirm stages; no rebuild."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
from late53_identity import expected_products,REVISION
from late53_audit import verify_completed_logs
from late53_descent_logic import POINTS,case_for,metric_rows,budgets,both_zero,both_all_slow,numeric_line
import base64,hashlib,sys,time
assert args['expected_revision']==REVISION and args['build_identity']=='late53-off-build.json'
assert not args.get('cases'),'this bounded experiment generates only the requested fixed stages'
RUN='late53-confirm-descend02';started=time.monotonic();original_active=(evidence/'active-build.json').read_bytes()
assert not (evidence/(RUN+'-progress.json')).exists(),'this experiment already started; inspect rather than replay'
pins=['27f3be0217a2d6d4b81bf4298f27ace0779a5119592f4f7b613068f704ee7c0d','c403a162b9ef9443380b73743e1be28cc7dabf9452c95e1271235c20a4752c47','32406c828bae9e6c8907706cd3f08687ece4dd5b7510158dbbe2006659da8798']
identity,paths,expected=expected_products(evidence,base,pins);build=identity['build']
driver=json.loads((evidence/'late53-driver.json').read_text());digest='da366a4e2deab9e34ac856c6d942c78d529f773195ccd9f82f5249b2aa76d51d'
assert driver['revision']==REVISION and driver['driver_sha256']==digest and driver['product_sha256']==pins and driver['target']==build+'/alltoall_late53-v1'
assert all(hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest()==value for name,value in driver['sources'].items()),'diagnostic source changed; no automatic build'
prior=json.loads((evidence/'late53-phase01-summary.json').read_text())
assert prior['library_revision']==REVISION and len(prior['completed_cases'])==6
assert json.loads((evidence/'qualification.json').read_text())['status']=='PASS','existing official qualification required; do not rerun it'
qualifications=['late53-w1-invalid01','late53-w1-free-check01','late53-w1-zero-clock-check01','late53-w1-400-clock-check01']
for label in qualifications:
    saved=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());config=json.loads((evidence/'cases'/(label+'-config.json')).read_text())
    assert label in prior['completed_cases'] and saved['status']=='PASS' and saved['returncode']==0 and saved['pass_rank_count']==64 and config['revision']==REVISION and config['case']==saved['case']
    text='\n'.join((evidence/'cases'/label/('rank'+str(rank)+'.log')).read_text() for rank in range(64))
    assert verify_completed_logs(text,saved['case']),'qualification evidence incomplete; no automatic repeat'
all_paths=[*paths,driver['target']];wanted=[*pins,digest]
verified=fanout('sha256sum '+shlex.join(all_paths),timeout=30,label=RUN+'-identity')
assert all([artifact_sha256(base64.b64decode(row['stdout']).decode(),path) for path in all_paths]==wanted for row in verified)
steps=[];stop_reason='';candidate_points=[]
def progress():
    value=dict(run=RUN,library_revision=REVISION,driver_sha256=digest,steps=steps,stop_reason=stop_reason,elapsed_s=time.monotonic()-started)
    path=evidence/(RUN+'-progress.json');temporary=evidence/(RUN+'-progress.tmp');temporary.write_text(json.dumps(value,indent=2));temporary.replace(path)
def run_case(stage,period,first,gap,tokens,batches,iterations):
    case=case_for(stage,period,first,gap,tokens,batches,iterations)
    label=case['label'];assert not (evidence/'cases'/(label+'-config.json')).exists(),'case already attempted; no replay'
    request=dict(args,cases=[case],expected_artifacts=pins);path=evidence/(label+'-args.json');path.write_text(json.dumps(request))
    out=evidence/(label+'-measure.out');err=evidence/(label+'-measure.err')
    with out.open('wb') as stdout,err.open('wb') as stderr:
        result=subprocess.run([sys.executable,str(Path(__file__).parent/'measure_late53.py'),'--args-file',str(path)],stdout=stdout,stderr=stderr)
    summary_path=evidence/'cases'/(label+'-summary.json')
    if result.returncode:
        report=dict(run=RUN,stage=stage,period_us=period,status='FAIL',child_exit_code=result.returncode,completed_steps=len(steps))
        if summary_path.exists():
            saved=json.loads(summary_path.read_text());report.update(pass_rank_count=saved.get('pass_rank_count'),returncode=saved.get('returncode'),failure_excerpt=saved.get('failure_excerpt',[])[:2])
        print(json.dumps(report,separators=(',',':')),flush=True);raise SystemExit(2)
    summary=json.loads(summary_path.read_text())
    assert summary['status']=='PASS' and summary['returncode']==0 and summary['pass_rank_count']==64 and summary['case']==case
    rows=metric_rows(summary)
    item=dict(stage=stage,label=label,period_us=period,first_us=first,gap_us=gap,batches=batches,iterations=iterations,rows=rows,raw_wall_us=[r['max_rank_wall_us'] for r in summary['timing']],speed=summary['speed'])
    steps.append(item);progress();return rows
progress()
initial=run_case('reverse',5600,875,1575,['unset','200','100','unset'],4,50)
if not both_zero(initial):
    stop_reason='P5600 independent repeat was not zero-slow for both budgets; no descent'
else:
    candidate_points.append(dict(period_us=5600,zero_slow_budgets=['100','200']))
    for period,first,gap in POINTS:
        screen=run_case('screen',period,first,gap,['100','200'],2,20)
        if both_all_slow(screen):
            stop_reason=f'P{period} screen: both budgets all slow; descent ended';break
        cold=run_case('cold',period,first,gap,['200','100'],4,50)
        if both_all_slow(cold):
            stop_reason=f'P{period} fresh-comm confirmation: both budgets all slow; descent ended';break
        zeros=[token for token,row in budgets(cold).items() if row['slow_batches']==0]
        if zeros:candidate_points.append(dict(period_us=period,zero_slow_budgets=zeros))
    else:stop_reason='Completed the three authorized smaller periods; no extra scan'
assert (evidence/'active-build.json').read_bytes()==original_active
progress()
full=dict(run=RUN,status='PASS',library_revision=REVISION,driver_sha256=digest,qualified_cases_reused=qualifications,product_rebuilt=False,steps=steps,stop_reason=stop_reason,observed_candidates=candidate_points,total_pipeline_s=time.monotonic()-started,scope='All stages use fresh MPI/comm and original warmup/i0 sync/Check/full-data/probe. Every native wait remains in raw wall. Observed counts only; no population or HCCL performance claim. No P5150, W2, Delta extension, budget expansion, or ON.')
payload=json.dumps(full,indent=2);(evidence/(RUN+'.json')).write_text(payload)
p=cloud(0,'cat > '+shared+'/summary/'+RUN+'.json',payload.encode());assert p.returncode==0
lines=['53c361ce driver da366a4e; qualification reused4; wall med/worst us; slow/total.']
lines += [numeric_line(item['stage'],item['period_us'],item['rows']) for item in steps]
lines += ['STOP '+stop_reason, f"total_s={full['total_pipeline_s']:.1f}; artifact=summary/{RUN}.json"]
compact='\n'.join(lines);assert len(compact)<=1100
print(compact,flush=True)
