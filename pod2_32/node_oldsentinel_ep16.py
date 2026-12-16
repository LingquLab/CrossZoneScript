"""Retest exact pre-TileXR Sentinel sources with the existing EP16 benchmark."""
import argparse
import json

import node_tilexr1216_ep16 as ep16

ROOT = ep16.ROOT
RECIPE = ROOT / 'oldsentinel1216/ep16/recipe'
PINS = dict(original='2e382568da63fe28f45f4397949465a0d20980e1',
            sentinel='6d2993886ed248f7c0425550a989406ffdb8d777')
TARGETS = dict(original='original', sentinel='sentinel')
AUTHORIZATION = dict(task='pod2-oldsentinel-ep16-1216', world_size=16, bs=256,
    backend='mte', revisions=PINS, phases=['correctness', 'profile', 'perf'],
    repeats=3, ep32='PAUSED', native_kernel_changes=False)


def bind():
    assert json.loads((RECIPE.parent / 'AUTHORIZED.json').read_text()) == AUTHORIZATION
    ep16.source.RECIPE = ROOT / 'tilexr1216/recipe'
    ep16.RECIPE, ep16.PINS, ep16.TARGETS = RECIPE, PINS, TARGETS
    ep16.CASE_PATTERNS = {variant:
        ('pr3' if variant == 'original' else 'sentinel') +
        '-16p-*-tilexr1216-oldsentinel-*' for variant in PINS}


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
        source_note='Retest exact historical 6d29938 kernel; do not apply cache or TileXR changes',
        performance_order=[['original', 'sentinel'], ['sentinel', 'original'], ['original', 'sentinel']])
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
            assert '-tilexr1216-oldsentinel-' in config['case']
            result = ep16.run(config, verify=bool(args.verify_json))
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print(json.dumps(dict(stage='OLDSENTINEL_EP16_NODE_ERROR',
            error=type(error).__name__, detail=str(error)[:350])), flush=True)
        raise SystemExit(1)
