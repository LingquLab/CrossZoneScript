"""Select an idle pair and compare PR3 with the exact old Sentinel commit."""
import json

import tilexr1216_ep16_controller as controller
from node_oldsentinel_ep16 import PINS, RECIPE, ROOT


def configurations():
    order = [('original', 'correctness', 0), ('sentinel', 'correctness', 0),
             ('original', 'profile', 0), ('sentinel', 'profile', 0)]
    for repeat in range(1, 4):
        order.extend((variant, 'perf', repeat) for variant in
            (('original', 'sentinel') if repeat % 2 else ('sentinel', 'original')))
    result = []
    for index, (variant, phase, repeat) in enumerate(order, 1):
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        result.append(dict(case=f'{prefix}-16p-bs256-tilexr1216-oldsentinel-r{repeat}-{phase}-mte',
            variant=variant, phase=phase, repeat=repeat, bs=256, backend='mte',
            port=63470 + index, domain=2470 + index))
    return result


if __name__ == '__main__':
    controller.PINS, controller.RECIPE = PINS, RECIPE
    controller.REPORT = ROOT / 'oldsentinel1216/ep16/reports/run01'
    controller.NODE_SCRIPT = 'node_oldsentinel_ep16.py'
    controller.configurations = configurations
    controller.REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='EP16_CONTROLLER_ERROR', error=type(error).__name__,
            detail=str(error)[:350])), flush=True)
        raise SystemExit(1)
