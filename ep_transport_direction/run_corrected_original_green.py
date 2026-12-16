"""Measure corrected URMA in both directions, retaining all passed MEM cases."""
import json
from pathlib import Path
import sys
import time

folder=Path(__file__).parent
sys.path.insert(0,str(folder));sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
from case_factory import REVISION,make_case
from harvest_case import harvest

destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
prior=json.loads((destination/'original-state-v1.json').read_text(encoding='utf-8'))
assert prior['phase']=='FINISHED','Previous direction batch is still active'
assert all(len(c.get('cleanup',[]))==2 and all(x['owned_remaining']==0 for x in c['cleanup'])
           for c in prior['cases'] if c.get('npu_started'))
prep=json.loads((destination/'corrected-prepared-v2.json').read_text(encoding='utf-8'))
assert prep['all_prepared'] and prep['build']['revision']==REVISION
assert all(n['status']=='PREPARED' and n['cpu_preflight_exit']==0 for n in prep['nodes'])
plans=[('urma',57,58),('urma',58,57)]
if not any(c.get('status')=='PASS' and c['transport']=='mem' and c['sender']==57 and c['receiver']==58 for c in prior['cases']):
    plans.append(('mem',57,58))
state_path=destination/'original-fixed-state-v2.json'
with state_path.open('x',encoding='utf-8') as f:f.write(json.dumps(dict(phase='STARTING',cases=[])))
started=time.monotonic();results=[]
for offset,(kind,sender,receiver) in enumerate(plans):
    remaining=2400-(time.monotonic()-started)
    if remaining<900:
        results.append(dict(phase='PAIR_BUDGET_ENDED',transport=kind,sender=sender,receiver=receiver));break
    case=make_case('original',kind,sender,receiver,8+offset)
    idle_budget=min(900,int(remaining)-900)
    source=case['controller'].replace('deadline = time.monotonic() + 900','deadline = time.monotonic() + '+str(idle_budget))
    compile(source,case['name']+':controller','exec')
    state_path.write_text(json.dumps(dict(phase='RUNNING_CASE',current=case['name'],cases=results)),encoding='utf-8')
    result=json.loads(run_jump('python3 -',input_data=source.encode(),timeout=idle_budget+850))
    target=destination/case['name'];target.mkdir(parents=True,exist_ok=True)
    (target/'run.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    row={k:result[k] for k in ['run_id','phase','status','npu_started','performance_contended','error'] if k in result}
    row.update(case=case['name'],transport=kind,sender=sender,receiver=receiver,cleanup=result.get('cleanup',[]))
    if result.get('status')=='PASS':
        verified=harvest(case,target,run_jump)
        row.update(ranks_verified=16,common_reference_verified=True,
            summary=[dict(target_local_device=r['target_local_device'],p50_us=r['p50_us'],
                completion_wait_us=r['profile_completion_wait_us']) for r in verified['cases']],
            perfetto_directory=str(target))
    else:
        row['errors']=[dict(node=i,errors=n.get('errors',[])[:4]) for i,n in enumerate(result.get('states',[]))]
    results.append(row)
    state_path.write_text(json.dumps(dict(phase='CASE_FINISHED',cases=results),indent=2),encoding='utf-8')
    if result.get('phase')=='WAITING_IDLE_WINDOW_ENDED':break
    if result.get('npu_started') and (len(result.get('cleanup',[]))!=2 or any(c['owned_remaining'] for c in result['cleanup'])):break
passed=len(results)==len(plans) and all(c.get('status')=='PASS' for c in results)
waiting=any(c['phase'] in ('WAITING_IDLE_WINDOW_ENDED','PAIR_BUDGET_ENDED') for c in results)
record=dict(phase='FINISHED',benchmark_status='PASS' if passed else 'WAITING_IDLE' if waiting else 'NOT_PASS',
            cases=results,prior_passed_mem=[c for c in prior['cases'] if c.get('status')=='PASS' and c['transport']=='mem'],
            evidence_saved=str(state_path))
state_path.write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps(record))
if not passed and not waiting:raise SystemExit(1)
