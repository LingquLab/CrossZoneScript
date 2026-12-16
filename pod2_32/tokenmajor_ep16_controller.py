"""Compare only the current fused layout and Step 1 on one idle EP16 pair."""
import json

import tilexr1216_ep16_controller as controller
from node_tokenmajor_ep16 import PINS, RECIPE, ROOT


def configurations():
    order = [(variant, phase, 0) for phase in ('correctness', 'profile') for variant in PINS]
    for repeat in range(1, 4):
        order.extend((variant, 'perf', repeat) for variant in
            (('baseline', 'tokenmajor') if repeat % 2 else ('tokenmajor', 'baseline')))
    return [dict(case=f'sentinel-16p-bs256-tilexr1216-tokenmajor-{variant}-r{repeat}-{phase}-mte',
        variant=variant, phase=phase, repeat=repeat, bs=256, backend='mte',
        port=63480 + index, domain=2480 + index)
        for index, (variant, phase, repeat) in enumerate(order, 1)]


if __name__ == '__main__':
    controller.PINS, controller.RECIPE = PINS, RECIPE
    controller.REPORT = ROOT / 'tokenmajor1216/ep16/reports/run01'
    controller.NODE_SCRIPT = 'node_tokenmajor_ep16.py'
    controller.configurations = configurations
    controller.REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='EP16_CONTROLLER_ERROR', error=type(error).__name__,
            detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
