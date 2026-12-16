"""固定两台空闲节点；三版先校验，再采集 profiling 和轮换计时。"""
import json

import tilexr1216_ep16_controller as controller
from node_castfuse_ep16 import PINS, RECIPE, ROOT


def configurations():
    order = [(variant, phase, 0) for phase in ('correctness', 'profile') for variant in PINS]
    variants = list(PINS)
    for repeat in range(1, 4):
        offset = repeat - 1
        order.extend((variant, 'perf', repeat) for variant in variants[offset:] + variants[:offset])
    result = []
    for index, (variant, phase, repeat) in enumerate(order, 1):
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        result.append(dict(case=f'{prefix}-16p-bs256-tilexr1216-castfuse-{variant}-r{repeat}-{phase}-mte',
            variant=variant, phase=phase, repeat=repeat, bs=256, backend='mte',
            port=63450 + index, domain=2450 + index))
    return result


if __name__ == '__main__':
    controller.PINS, controller.RECIPE = PINS, RECIPE
    controller.REPORT = ROOT / 'castfuse1216/ep16/reports/run01'
    controller.NODE_SCRIPT = 'node_castfuse_ep16.py'
    controller.configurations = configurations
    controller.REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='EP16_CONTROLLER_ERROR', error=type(error).__name__,
                              detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
