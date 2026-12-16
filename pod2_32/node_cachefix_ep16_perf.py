"""复用已验证的修复源码；本次授权仅运行EP16原版/修复版对照。"""
import argparse
import json

import node_tilexr1216_ep16 as ep16
from node_sentinel_cachefix import PIN, TARGET

ROOT = ep16.ROOT
RECIPE = ROOT / 'tilexr1216/cachefix-ep16-perf/recipe'
PINS = dict(original=ep16.source.CONTROLS['original'], sentinel=PIN)
TARGETS = dict(original='original', sentinel=TARGET)
AUTHORIZATION = dict(task='pod2-cachefix-ep16-perf1216', world_size=16, bs=256, backend='mte',
    revisions=PINS, phases=['correctness', 'profile', 'perf'], repeats=3,
    scope='User requested fixed-cache EP16 performance and original/fixed profiling; EP32 remains paused')


def bind():
    assert json.loads((RECIPE.parent / 'AUTHORIZED.json').read_text()) == AUTHORIZATION
    ep16.source.PIN, ep16.source.TARGET = PIN, TARGET
    ep16.source.RECIPE = ROOT / 'tilexr1216/correctness/cachefix/recipe'
    ep16.RECIPE, ep16.PINS, ep16.TARGETS = RECIPE, PINS, TARGETS


def prepare():
    RECIPE.parent.mkdir(parents=True, exist_ok=True)
    authorization = RECIPE.parent / 'AUTHORIZED.json'
    if authorization.exists():
        assert json.loads(authorization.read_text()) == AUTHORIZATION
    else:
        authorization.write_text(json.dumps(AUTHORIZATION, indent=2))
    bind()
    result = ep16.prepare()
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    plan['authorization'] = AUTHORIZATION
    plan['source_branch'] = 'codex/megamoe-combine-sentinel-nosync'
    plan['source_note'] = 'Reuse exact 5eea229 native sources; branch head 51c4b78 differs only in documentation'
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    return dict(result, source_branch=plan['source_branch'], ep32='PAUSED')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args = parser.parse_args()
    try:
        if args.prepare:
            result = prepare()
        else:
            bind()
            config = json.loads(args.verify_json or args.config_json)
            assert '-tilexr1216-cachefixperf-' in config['case']
            result = ep16.run(config, verify=bool(args.verify_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print(json.dumps(dict(stage='CACHEFIX_EP16_NODE_ERROR', error=type(error).__name__, detail=str(error)[:350])), flush=True)
        raise SystemExit(1)
