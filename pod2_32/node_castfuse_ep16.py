"""为三版 EP16 对照生成同一 benchmark，并核对各版本的固定源码。"""
import argparse
import json

import node_tilexr1216_ep16 as ep16
from node_castfuse_build import PIN, TARGET, RECIPE as BUILD_RECIPE

ROOT = ep16.ROOT
RECIPE = ROOT / 'castfuse1216/ep16/recipe'
PINS = dict(original='2e382568da63fe28f45f4397949465a0d20980e1',
            sentinel='5eea22992428c920b7a62dde1afab853c5a47486', fused=PIN)
TARGETS = dict(original='original', sentinel='sentinel-cachefix1216', fused=TARGET)
AUTHORIZATION = dict(task='pod2-castfuse-ep16-1216', world_size=16, bs=256,
    backend='mte', revisions=PINS, phases=['correctness', 'profile', 'perf'],
    repeats=3, ep32='PAUSED')


def bind():
    assert json.loads((RECIPE.parent / 'AUTHORIZED.json').read_text()) == AUTHORIZATION
    ep16.source.PIN, ep16.source.TARGET, ep16.source.RECIPE = PIN, TARGET, BUILD_RECIPE
    ep16.RECIPE, ep16.PINS, ep16.TARGETS = RECIPE, PINS, TARGETS
    ep16.CASE_PATTERNS = {variant:
        ('pr3' if variant == 'original' else 'sentinel') +
        '-16p-*-tilexr1216-castfuse-' + variant + '-*' for variant in PINS}


def prepare():
    RECIPE.parent.mkdir(parents=True, exist_ok=True)
    authorization = RECIPE.parent / 'AUTHORIZED.json'
    if authorization.exists():
        assert json.loads(authorization.read_text()) == AUTHORIZATION
    else:
        authorization.write_text(json.dumps(AUTHORIZATION, indent=2))
    bind()
    result = ep16.prepare()
    path = RECIPE / 'benchmark-plan.json'
    plan = json.loads(path.read_text())
    plan.update(authorization=AUTHORIZATION,
        source_branch='codex/megamoe-combine-sentinel-nosync',
        performance_order=[['original', 'sentinel', 'fused'],
                           ['sentinel', 'fused', 'original'],
                           ['fused', 'original', 'sentinel']])
    path.write_text(json.dumps(plan, indent=2))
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
            assert '-tilexr1216-castfuse-' + config['variant'] + '-' in config['case']
            result = ep16.run(config, verify=bool(args.verify_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print(json.dumps(dict(stage='CASTFUSE_EP16_NODE_ERROR', error=type(error).__name__,
                              detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
