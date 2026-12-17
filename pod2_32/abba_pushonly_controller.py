"""Run performance first; profiling requires a completed performance receipt."""
import argparse
import concurrent.futures as cf
import functools
import json

import controller as transport
import tilexr1216_ep16_controller as controller
import pushonly_perf1217_controller as device_check
from node_abba_pushonly import PINS, RECIPE, ROOT

original_wait_pair = controller.wait_pair
preflight_done = False


def wait_pair(selected, timeout=120):
    global preflight_done
    pair, states = original_wait_pair(selected,timeout)
    if pair and not preflight_done:
        device_check.RECIPE, device_check.REPORT = RECIPE, controller.REPORT
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(device_check.preflight,pair))
        (controller.REPORT/'device-preflight.json').write_text(json.dumps(rows,indent=2))
        print(json.dumps(dict(stage='ABBA_DEVICE_PREFLIGHT',nodes=rows)),flush=True)
        assert all(row['status']=='PASS' for row in rows)
        preflight_done = True
        pair,states = original_wait_pair(pair,timeout)
    return pair,states


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase',choices=('perf','profile'),required=True)
    args = parser.parse_args()
    controller.PINS, controller.RECIPE = PINS,RECIPE
    controller.REPORT = ROOT/'pushonlyabba1217/ep16/reports'/args.phase
    controller.REPORT.mkdir(parents=True,exist_ok=True)
    if args.phase == 'profile':
        performance = controller.REPORT.parent/'perf'
        assert len(json.loads((performance/'complete.json').read_text())) == 1, 'PERFORMANCE_NOT_COMPLETE'
        nodes = json.loads((performance/'nodes.json').read_text())
        target = controller.REPORT/'nodes.json'
        assert not target.exists() or json.loads(target.read_text()) == nodes
        target.write_text(json.dumps(nodes))
    config = dict(case='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-'+args.phase+'-mte',
        variant='tokenmajor',phase=args.phase,repeat=1,bs=256,backend='mte',
        port=63621 if args.phase=='perf' else 63622,domain=2621 if args.phase=='perf' else 2622)
    controller.configurations = lambda:[config]
    controller.NODE_SCRIPT = 'node_abba_pushonly.py'
    controller.wait_pair = wait_pair
    transport.remote = functools.partial(transport.remote,timeout=1240)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='ABBA_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
