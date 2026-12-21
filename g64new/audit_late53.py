"""Keep original wall and report same-comm catchup controls without selecting a short batch."""
from settings import load_request,evidence_dir
from late53_audit import late_instability
import json
args,config=load_request();e=evidence_dir(config)
for case in args['cases']:
    if case.get('mode','perf')!='perf':continue
    summary=json.loads((e/'cases'/(case['label']+'-summary.json')).read_text());assert summary['status']=='PASS'
    result=dict(label=case['label'],library_revision=args['expected_revision'],rows=late_instability(summary),speed=summary['speed'],scope='Same-comm OFF unset/0/100/200/400us/unset controls. Raw wall retains all waits and phase costs. Compare observed slow counts with denominators and worst wall; no population stability claim, no hard Delta correction, no W2.')
    (e/(case['label']+'-instability.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
