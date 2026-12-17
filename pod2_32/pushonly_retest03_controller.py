"""Fresh PR3/d6/token-major performance batch: one 10+30 run per version."""
import concurrent.futures as cf
import json

import pushonly_perf1217_controller as device_check
import tilexr1216_ep16_controller as controller
from node_pushonly1217 import PINS, RECIPE, ROOT

REPORT = ROOT / 'pushonly1217ram/ep16/reports/retest03'
original_wait_pair = controller.wait_pair
preflight_done = False


def configurations():
    return [dict(case=f'{"pr3" if variant == "original" else "sentinel"}-16p-bs256-tilexr1216-pushonly1217ram-{variant}-r1-perf-retest03-mte',
                 variant=variant, phase='perf', repeat=1, bs=256, backend='mte',
                 port=63540 + index, domain=2540 + index)
            for index, variant in enumerate(PINS, 1)]


def wait_pair(selected, timeout=120):
    global preflight_done
    pair, states = original_wait_pair(selected, timeout)
    if pair and not preflight_done:
        device_check.REPORT = REPORT
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(device_check.preflight, pair))
        (REPORT / 'device-preflight.json').write_text(json.dumps(rows, indent=2))
        print(json.dumps(dict(stage='PUSH_ONLY_RETEST_DEVICE_PREFLIGHT', nodes=rows)), flush=True)
        assert all(row['status'] == 'PASS' for row in rows), 'DEVICE_PREFLIGHT_FAILED'
        preflight_done = True
        pair, states = original_wait_pair(pair, timeout)
    return pair, states


if __name__ == '__main__':
    controller.PINS, controller.RECIPE, controller.REPORT = PINS, RECIPE, REPORT
    controller.NODE_SCRIPT = 'node_pushonly1217.py'
    controller.configurations, controller.wait_pair = configurations, wait_pair
    REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='PUSH_ONLY_RETEST_CONTROLLER_ERROR', error=type(error).__name__, detail=str(error)[:240])), flush=True)
        raise SystemExit(1)
