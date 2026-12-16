"""Run independent scoped cases sequentially, each behind its own idle gate."""
import json
import os
from pathlib import Path
import sys
import time

folder=Path(__file__).parent
sys.path.insert(0,str(folder));sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
from case_factory import make_case
from harvest_case import harvest

pair=os.environ['EP_DIRECTION_PAIR']
assert pair == 'pod1', 'Use run_corrected_original_green.py for the original pair; retain passed MEM data'
first,second=(57,58) if pair=='original' else (55,56)
base_ordinal=0 if pair=='original' else 4
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
runtime=None
if pair=='pod1':
    prep=json.loads((destination/'pod1-prepared-v2.json').read_text(encoding='utf-8'))
    assert prep['all_prepared'], 'POD1 fixture compatibility check has not passed'
    assert all(n['container']=='megamoepod-4abdd6b8-transport-v1' and
               n['python_alias']=='/opt/megamoepod/python3' for n in prep['nodes'])
    runtime=dict(container='megamoepod-4abdd6b8-transport-v1',python='/opt/megamoepod/python3')
else:
    prepare_path=destination/'prepare-v1.json'
    if prepare_path.exists():
        prep=json.loads(prepare_path.read_text(encoding='utf-8'))
    else:
        # Independently read receipts prove this pair ready even if POD1 failed.
        diagnostic=json.loads((destination/'diagnose-prepare-v2.json').read_text(encoding='utf-8'))
        assert diagnostic['read_only'] and not diagnostic['npu_started']
        prep=diagnostic['receipt']
assert prep['build']['revision']=='8b37b233b275103144ac78492db2892a860a4d5f'
assert prep['build']['build_exit']==0 and not prep['npu_started']
for suffix in (first,second):
    row=next(n for n in prep.get('nodes',[]) if n['host']=='7.248.102.'+str(suffix))
    assert row['status']=='PREPARED' and row['cpu_preflight_exit']==0
state_path=destination/(pair+'-state-v2.json')
with state_path.open('x',encoding='utf-8') as f:f.write(json.dumps(dict(phase='STARTING',cases=[])))
started=time.monotonic();results=[]
plans=[('urma',first,second),('mem',second,first),('urma',second,first),('mem',first,second)]
for offset,(kind,sender,receiver) in enumerate(plans):
    remaining=2400-(time.monotonic()-started)
    if remaining<900:
        results.append(dict(phase='PAIR_BUDGET_ENDED',transport=kind,sender=sender,receiver=receiver))
        break
    case=make_case(pair,kind,sender,receiver,base_ordinal+offset,runtime=runtime)
    idle_budget=min(900,int(remaining)-900)
    source=case['controller'].replace('deadline = time.monotonic() + 900',
        'deadline = time.monotonic() + '+str(idle_budget))
    compile(source,case['name']+':bounded_controller','exec')
    state_path.write_text(json.dumps(dict(phase='RUNNING_CASE',current=case['name'],cases=results)),encoding='utf-8')
    result=json.loads(run_jump('python3 -',input_data=source.encode(),timeout=idle_budget+850))
    case_destination=destination/case['name'];case_destination.mkdir(parents=True,exist_ok=True)
    (case_destination/'run.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    row={k:result[k] for k in ['run_id','phase','status','npu_started','performance_contended','error'] if k in result}
    row.update(case=case['name'],transport=kind,sender=sender,receiver=receiver)
    row['cleanup']=result.get('cleanup',[])
    if result.get('status')=='PASS':
        verified=harvest(case,case_destination,run_jump)
        row.update(ranks_verified=verified['ranks_verified'],common_reference_verified=True,
            summary=[dict(target_local_device=r['target_local_device'],p50_us=r['p50_us'],
                          completion_wait_us=r['profile_completion_wait_us']) for r in verified['cases']],
            perfetto_directory=str(case_destination))
    else:
        row['errors']=[dict(node=i,errors=n.get('errors',[])[:3]) for i,n in enumerate(result.get('states',[]))]
    results.append(row)
    state_path.write_text(json.dumps(dict(phase='CASE_FINISHED',cases=results),indent=2),encoding='utf-8')
    if result.get('phase')=='WAITING_IDLE_WINDOW_ENDED':break
    if result.get('npu_started') and (len(result.get('cleanup',[]))!=2 or any(c['owned_remaining'] for c in result['cleanup'])):
        break
all_pass=len(results)==4 and all(r.get('status')=='PASS' for r in results)
waiting=any(r['phase'] in ('WAITING_IDLE_WINDOW_ENDED','PAIR_BUDGET_ENDED') for r in results)
record=dict(pair=pair,benchmark_status='PASS' if all_pass else 'WAITING_IDLE' if waiting else 'NOT_PASS',
            phase='FINISHED',cases=results,
            runtime_environments=[{k:n[k] for k in ['host','container','sdk','python','packages'] if k in n} for n in prep['nodes'] if n['host'] in ['7.248.102.'+str(first),'7.248.102.'+str(second)]],
            evidence_saved=str(state_path))
state_path.write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps(record))
if not all_pass and not waiting:raise SystemExit(1)
