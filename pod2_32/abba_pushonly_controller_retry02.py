"""Resume an unstarted ABBA case with progress visible during device preflight."""
import argparse
import functools
import json

import abba_pushonly_controller as coordinator
import controller as transport
import tilexr1216_ep16_controller as controller
from abba_preflight_retry02 import preflight
from node_abba_pushonly import PINS,RECIPE,ROOT


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase',choices=('perf','profile'),required=True)
    args=parser.parse_args()
    controller.PINS,controller.RECIPE=PINS,RECIPE
    controller.REPORT=ROOT/'pushonlyabba1217/ep16/reports'/args.phase
    controller.REPORT.mkdir(parents=True,exist_ok=True)
    for name in ('controller-state.json','device-preflight.json'):
        path=controller.REPORT/name
        backup=path.with_name(path.stem+'-before-retry02.json')
        if path.is_file() and not backup.exists():backup.write_bytes(path.read_bytes())
    if args.phase=='profile':
        perf=controller.REPORT.parent/'perf'
        assert len(json.loads((perf/'complete.json').read_text()))==1,'PERFORMANCE_NOT_COMPLETE'
        nodes=json.loads((perf/'nodes.json').read_text())
        selection=controller.REPORT/'nodes.json'
        assert not selection.exists() or json.loads(selection.read_text())==nodes
        selection.write_text(json.dumps(nodes))
    coordinator.device_check.preflight=functools.partial(preflight,recipe=RECIPE,report=controller.REPORT)
    config=dict(case='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-'+args.phase+'-mte',
        variant='tokenmajor',phase=args.phase,repeat=1,bs=256,backend='mte',
        port=63621 if args.phase=='perf' else 63622,domain=2621 if args.phase=='perf' else 2622)
    controller.configurations=lambda:[config]
    controller.NODE_SCRIPT='node_abba_pushonly.py'
    controller.wait_pair=coordinator.wait_pair
    transport.remote=functools.partial(transport.remote,timeout=1240)
    try:raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='ABBA_RETRY_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
