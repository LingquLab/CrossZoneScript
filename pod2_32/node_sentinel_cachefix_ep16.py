"""复用固定cache修复源码，独立运行EP16逐轮正确性测试。"""
import argparse
import json
import sys

import node_tilexr1216_ep16 as ep16
from node_sentinel_cachefix import PIN, TARGET

ROOT = ep16.ROOT
RECIPE = ROOT / 'tilexr1216/correctness/cachefix-ep16/recipe'


def bind():
    assert (ROOT / 'tilexr1216/PERFORMANCE.PAUSED').is_file(), 'PERFORMANCE_PAUSE_REQUIRED'
    ep16.source.PIN, ep16.source.TARGET = PIN, TARGET
    ep16.source.RECIPE = ROOT / 'tilexr1216/correctness/cachefix/recipe'
    ep16.RECIPE, ep16.PINS, ep16.TARGETS = RECIPE, {'sentinel': PIN}, {'sentinel': TARGET}


def prepare():
    bind()
    result = ep16.prepare()
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    plan['performance'] = dict(status='PAUSED', scheduled=False)
    plan['profiling'] = dict(scheduled=False)
    plan['correctness'].update(fresh_processes=2, banks=[0, 1, 0, 1], phase_trace=False)
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    return dict(result, stage='SENTINEL_CACHEFIX_EP16_READY', revision=PIN, performance='PAUSED')


def run(config):
    bind()
    assert config['phase'] == 'correctness' and config['variant'] == 'sentinel'
    output = ROOT / config['case'] / ('node' + str(config['rank']))
    verify = output.exists()
    if verify:
        assert (output / 'exit').is_file(), 'EXISTING_EP16_EXECUTION_REQUIRES_READ_ONLY_RECOVERY'
        assert (output / 'exit').read_text().strip() == '0', 'EXISTING_EP16_FAILURE_NOT_REPLAYED'
    result = ep16.run(config, verify=verify)
    return dict(result, stage='SENTINEL_CACHEFIX_EP16_CASE', warmups=0,
        checked_iterations_per_rank=4, banks=[0, 1, 0, 1], performance='PAUSED')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--config-json')
    args = parser.parse_args()
    try:
        result = prepare() if args.prepare else run(json.loads(args.config_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print('SENTINEL_CACHEFIX_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:350], file=sys.stderr)
        raise SystemExit(1)
