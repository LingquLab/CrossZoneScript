"""Resume only the nine unmeasured performance cases; preserve the six passed cases."""
import concurrent.futures as cf
import json
from pathlib import Path
import shlex

import controller as transport
import tilexr1216_ep16_controller as controller
from node_pushonly1217 import PINS, RECIPE, ROOT

REPORT = ROOT / 'pushonly1217ram/ep16/reports/perf02'
FIXED_NODES = [65, 66]
original_wait_pair = controller.wait_pair
preflight_done = False


def configurations():
    order = []
    for repeat, variants in enumerate((('original', 'fused', 'tokenmajor'),
                                       ('fused', 'tokenmajor', 'original'),
                                       ('tokenmajor', 'original', 'fused')), 1):
        order.extend((variant, repeat) for variant in variants)
    return [dict(case=f'{"pr3" if variant == "original" else "sentinel"}-16p-bs256-tilexr1216-pushonly1217ram-{variant}-r{repeat}-perf-retry02-mte',
        variant=variant, phase='perf', repeat=repeat, bs=256, backend='mte',
        port=63580 + index, domain=2580 + index)
        for index, (variant, repeat) in enumerate(order, 1)]


def preflight(node):
    check = '''import json,torch,torch_npu
for device in range(8):
 torch.npu.set_device(device)
 torch.npu.synchronize()
print(json.dumps(dict(stage='PUSH_ONLY_DEVICE_PREFLIGHT_OK',devices=8)),flush=True)
'''
    program = 'set -eo pipefail\nsource ' + shlex.quote(str(RECIPE / 'run-env.sh')) + '\n'
    program += 'python3 -c ' + shlex.quote(check) + '\n'
    verify = "import hashlib,json,pathlib;p=pathlib.Path(" + repr(str(RECIPE)) + ");plan=json.loads((p/'benchmark-plan.json').read_text());assert hashlib.sha256((p/'run-image-pushonly1217.sh').read_bytes()).hexdigest()==plan['generated']['run-image-pushonly1217.sh']"
    command = 'set -e\npython3 -c ' + shlex.quote(verify) + '\n'
    command += shlex.join(['timeout', '-k', '10s', '120s', 'bash', str(RECIPE / 'run-image-pushonly1217.sh'), '/bin/bash', '-c', program])
    code, out, err = transport.remote(node, command, timeout=150)
    (REPORT / f'device-preflight-node{node}.log').write_text(out + '\n' + err)
    rows = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
    passed = code == 0 and any(row.get('stage') == 'PUSH_ONLY_DEVICE_PREFLIGHT_OK' and row['devices'] == 8 for row in rows)
    cleanup = [row['image_cleanup'] for row in rows if 'image_cleanup' in row]
    passed = passed and bool(cleanup) and all(row['after'] == 0 for row in cleanup)
    errors = [line[:250] for line in (out + '\n' + err).splitlines()
              if any(word in line for word in ('RuntimeError:', '507033', 'device retain', 'rtSetDevice'))][:3]
    return dict(node=node, status='PASS' if passed else 'FAIL', exit_code=code, devices=8 if passed else 0, errors=errors)


def wait_pair(selected, timeout=120):
    global preflight_done
    assert selected is None or selected == FIXED_NODES
    pair, states = original_wait_pair(FIXED_NODES, timeout)
    if pair and not preflight_done:
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(preflight, pair))
        (REPORT / 'device-preflight.json').write_text(json.dumps(rows, indent=2))
        print(json.dumps(dict(stage='PUSH_ONLY_DEVICE_PREFLIGHT', nodes=rows)), flush=True)
        assert all(row['status'] == 'PASS' for row in rows), 'DEVICE_PREFLIGHT_FAILED'
        preflight_done = True
        # Let the preflight processes release their own contexts, then recheck occupancy.
        pair, states = original_wait_pair(FIXED_NODES, timeout)
    return pair, states


if __name__ == '__main__':
    controller.PINS, controller.RECIPE, controller.REPORT = PINS, RECIPE, REPORT
    controller.NODE_SCRIPT = 'node_pushonly1217.py'
    controller.configurations, controller.wait_pair = configurations, wait_pair
    REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(controller.execute())
    except Exception as error:
        print(json.dumps(dict(stage='PUSH_ONLY_PERF_CONTROLLER_ERROR', error=type(error).__name__, detail=str(error)[:240])), flush=True)
        raise SystemExit(1)
