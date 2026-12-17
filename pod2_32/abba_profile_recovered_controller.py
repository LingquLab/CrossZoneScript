"""Use the completed device preflight; wait for idle and retry only profiling."""
import functools
import json

import controller as transport
import tilexr1216_ep16_controller as controller
from node_abba_pushonly import PINS,RECIPE,ROOT


if __name__=='__main__':
    controller.PINS,controller.RECIPE=PINS,RECIPE
    controller.REPORT=ROOT/'pushonlyabba1217/ep16/reports/profile'
    perf=controller.REPORT.parent/'perf'
    assert len(json.loads((perf/'complete.json').read_text()))==1
    nodes=json.loads((perf/'nodes.json').read_text())
    assert json.loads((controller.REPORT/'nodes.json').read_text())==nodes==[65,66]
    preflight=json.loads((controller.REPORT/'device-preflight.json').read_text())
    assert sorted(row['node'] for row in preflight)==nodes
    assert all(row['status']=='PASS' and row['exit_code']==0 and row['completed_devices']==8 and
        len(row['child_exits'])==8 and {child['device'] for child in row['child_exits']}==set(range(8)) and
        all(child['return_code']==0 for child in row['child_exits']) and len(row['cleanup'])==1 and
        all(item['after']==0 and not item['lazy_detached'] and not item['retain_directory'] for item in row['cleanup'])
        for row in preflight)
    print(json.dumps(dict(stage='ABBA_PRIOR_PREFLIGHT_VALIDATED',nodes=nodes,devices=16,
                          new_preflight_processes=0)),flush=True)
    original=controller.wait_pair
    controller.wait_pair=lambda selected,timeout=120:original(selected,timeout=240)
    config=dict(case='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-profile-mte',
        variant='tokenmajor',phase='profile',repeat=1,bs=256,backend='mte',port=63622,domain=2622)
    controller.configurations=lambda:[config]
    controller.NODE_SCRIPT='node_abba_pushonly.py'
    transport.remote=functools.partial(transport.remote,timeout=1240)
    try:raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='ABBA_RECOVERED_PROFILE_ERROR',error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
