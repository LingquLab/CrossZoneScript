"""Run the three push-only variants on one pair of wholly idle EP16 nodes."""
import json

import tilexr1216_ep16_controller as controller
from node_pushonly1217 import PINS, RECIPE, ROOT


def configurations():
    order = [(variant, phase, 0) for phase in ('correctness', 'profile') for variant in PINS]
    for repeat, variants in enumerate((('original', 'fused', 'tokenmajor'),
                                       ('fused', 'tokenmajor', 'original'),
                                       ('tokenmajor', 'original', 'fused')), 1):
        order.extend((variant, 'perf', repeat) for variant in variants)
    return [dict(case=f'{"pr3" if variant == "original" else "sentinel"}-16p-bs256-tilexr1216-pushonly1217ram-{variant}-r{repeat}-{phase}-mte',
                 variant=variant, phase=phase, repeat=repeat, bs=256, backend='mte',
                 port=63560 + index, domain=2560 + index)
            for index, (variant, phase, repeat) in enumerate(order, 1)]


if __name__ == '__main__':
    controller.PINS, controller.RECIPE = PINS, RECIPE
    controller.REPORT = ROOT / 'pushonly1217ram/ep16/reports/run01'
    controller.NODE_SCRIPT = 'node_pushonly1217.py'
    controller.configurations = configurations
    controller.REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='PUSH_ONLY_CONTROLLER_ERROR', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
