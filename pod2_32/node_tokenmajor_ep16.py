"""Use one layout-aware fixture for the fused baseline and token-major candidate."""
import argparse
import hashlib
import json

import make_bench
import node_tilexr1216_ep16 as ep16
from node_tokenmajor_build import BASELINE, PIN, TARGET

ROOT = ep16.ROOT
RECIPE = ROOT / 'tokenmajor1216/ep16/recipe'
BASE_RECIPE = RECIPE.parent / 'base-recipe'
PINS = dict(baseline=BASELINE, tokenmajor=PIN)
TARGETS = dict(baseline='sentinel-castfuse1216', tokenmajor=TARGET)
LAYOUTS = dict(baseline='slot-major', tokenmajor='token-major')
AUTHORIZATION = dict(task='pod2-tokenmajor-step1-ep16-1216', world_size=16, bs=256,
    backend='mte', revisions=PINS, phases=['correctness', 'profile', 'perf'],
    repeats=3, step=1, ep32='PAUSED')


def adapt_benchmark(text):
    marker = '            if args.sentinel:\n                assert (banks.view(torch.int16) == 0x7fc0).all().item()'
    replacement = '''            token_major = bool(state.get('combine_token_major', False))
            routed_banks = banks[:, :topk]
            if token_major:
                routed_banks = routed_banks.view(num_banks, tokens, topk, hidden).transpose(1, 2)
''' + marker
    text = make_bench.once(text, marker, replacement)
    text = make_bench.once(text,
        "                    state['source_metadata'][start:start + len(rows)].copy_((source << 24) | (slot * tokens + token))",
        "                    combine_rows = token * topk + slot if token_major else slot * tokens + token\n"
        "                    state['source_metadata'][start:start + len(rows)].copy_((source << 24) | combine_rows)")
    text = make_bench.once(text, 'tail = banks[bank, :topk, :, 255::256]',
        'tail = routed_banks[bank, :, :, 255::256]')
    text = make_bench.once(text, 'world_size=world, sentinel=args.sentinel, urma=args.urma,',
        "world_size=world, receive_layout='token-major' if token_major else 'slot-major', sentinel=args.sentinel, urma=args.urma,")
    text = make_bench.once(text, 'state = inputs = buffer = banks = dst_metadata = None',
        'state = inputs = buffer = banks = routed_banks = dst_metadata = None')
    snapshot = 'gm = banks[bank, :, bad_token, begin:begin + 256].cpu().contiguous()'
    if snapshot in text:
        text = make_bench.once(text, snapshot,
            'gm = torch.cat((routed_banks[bank, :, bad_token, begin:begin + 256], '
            'banks[bank, topk:, bad_token, begin:begin + 256]), dim=0).cpu().contiguous()')
    compile(text, 'tokenmajor_bench.py', 'exec')
    return text


def bind():
    assert json.loads((RECIPE.parent / 'AUTHORIZED.json').read_text()) == AUTHORIZATION
    ep16.source.RECIPE = ROOT / 'tilexr1216/recipe'
    ep16.RECIPE, ep16.PINS, ep16.TARGETS = RECIPE, PINS, TARGETS
    ep16.CASE_PATTERNS = {variant: 'sentinel-16p-*-tilexr1216-tokenmajor-' + variant + '-*'
                         for variant in PINS}


def prepare():
    RECIPE.parent.mkdir(parents=True, exist_ok=True)
    authorization = RECIPE.parent / 'AUTHORIZED.json'
    if authorization.exists():
        assert json.loads(authorization.read_text()) == AUTHORIZATION
    else:
        authorization.write_text(json.dumps(AUTHORIZATION, indent=2))
    bind()
    ep16.RECIPE = BASE_RECIPE
    result = ep16.prepare()
    ep16.RECIPE = RECIPE
    RECIPE.mkdir(exist_ok=True)
    generated = {}
    for name in ('bench.py', 'correctness_bench.py', 'run-case.sh', 'run-env.sh'):
        text = (BASE_RECIPE / name).read_text()
        if name.endswith('.py'):
            text = adapt_benchmark(text)
        path = RECIPE / name
        if path.exists():
            assert path.read_text() == text, 'EXISTING_TOKENMAJOR_RECIPE_DIFFERS'
        else:
            path.write_text(text)
        generated[name] = hashlib.sha256(text.encode()).hexdigest()
    for variant in PINS:
        name = 'phase-names-' + variant + '.json'
        (RECIPE / name).write_text((BASE_RECIPE / name).read_text())
    plan = json.loads((BASE_RECIPE / 'benchmark-plan.json').read_text())
    plan.update(authorization=AUTHORIZATION, generated=generated,
        source_branch='codex/megamoe-combine-sentinel-nosync-token-major',
        receive_layouts=LAYOUTS, fixture_change='layout-aware metadata and logical routed views; timed launch unchanged',
        original_benchmark_sha256=plan['generated']['bench.py'])
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    return dict(result, bench_sha256=generated['bench.py'], receive_layouts=LAYOUTS,
        source_branch=plan['source_branch'], ep32='PAUSED')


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
            assert '-tilexr1216-tokenmajor-' + config['variant'] + '-' in config['case']
            result = ep16.run(config, verify=bool(args.verify_json))
            if result.get('status') == 'PASS':
                folder = ROOT / config['case'] / ('node' + str(config['rank']))
                for rank in range(8 * config['rank'], 8 * (config['rank'] + 1)):
                    records = json.loads((folder / f'rank{rank:02d}.json').read_text())
                    assert all(row['receive_layout'] == LAYOUTS[config['variant']] for row in records)
                result['receive_layout'] = LAYOUTS[config['variant']]
        print(json.dumps(result), flush=True)
        raise SystemExit(result.get('exit_code', 0))
    except Exception as error:
        print(json.dumps(dict(stage='TOKENMAJOR_EP16_NODE_ERROR', error=type(error).__name__,
            detail=str(error)[:400])), flush=True)
        raise SystemExit(1)
