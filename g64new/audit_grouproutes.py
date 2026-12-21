"""Observed slow-batch counts after full checks, with unchanged wall boundaries."""
from settings import load_request,evidence_dir
from group_route_audit import instability_rows
import json
args,config=load_request();e=evidence_dir(config)
for case in args['cases']:
    if case.get('mode','perf')!='perf':continue
    summary=json.loads((e/'cases'/(case['label']+'-summary.json')).read_text());assert summary['status']=='PASS'
    result=dict(label=case['label'],library_revision=args['expected_revision'],rows=instability_rows(summary),speed=summary['speed'],scope='OFF same-comm W1/r768, initial sync/Check/global stop retained, printing deferred to batch end. Raw wall includes launch and remaining schedule waits. Slow count threshold wall>P+max(50us,2%P); observed short-batch counts, not population rates. Planned movement bytes, not wire counters.')
    (e/(case['label']+'-instability.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
