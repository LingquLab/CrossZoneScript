"""验证接收读取修复；只运行无 warmup、无 trace 的逐轮正确性用例。"""
import argparse
import json
from pathlib import Path
import sys

import make_bench
import node_case
import node_tilexr_reduce1216 as candidate
from node_preload_diagnose import SNAPSHOT

ROOT = node_case.ROOT
BASE = 'c6b9053535e338f7173e74f3f0a4aa84900bfc06'
PIN = '5eea22992428c920b7a62dde1afab853c5a47486'
TARGET = 'sentinel-cachefix1216'
RECIPE = ROOT / 'tilexr1216/correctness/cachefix/recipe'


def bind():
    assert (ROOT / 'tilexr1216/PERFORMANCE.PAUSED').is_file(), 'PERFORMANCE_PAUSE_REQUIRED'
    candidate.verify_source(ROOT / 'tilexr-reduce1216', BASE)
    candidate.PIN, candidate.TARGET, candidate.RECIPE = PIN, TARGET, RECIPE
    candidate.PINS = dict(original=candidate.CONTROLS['original'], sentinel=PIN)
    node_case.RECIPE = RECIPE


def build():
    bind()
    candidate.build()
    source = (RECIPE / 'correctness_bench.py').read_text()
    marker = "                    if mismatch or nan or tail_mismatch:\n                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} tail={tail_mismatch}')\n"
    replacement = '''                    local_bad = bool(mismatch or nan or tail_mismatch)
                    global_bad = torch.tensor([int(local_bad)], dtype=torch.int64)
                    dist.all_reduce(global_bad)
                    if local_bad:
''' + SNAPSHOT + '''                    if int(global_bad.item()):
                        raise RuntimeError(f'COLLECTIVE_OUTPUT_CHECK_FAILED rank={rank} local_bad={local_bad} mismatch={mismatch} nan={nan} tail={tail_mismatch}')
'''
    source = make_bench.once(source, marker, replacement)
    compile(source, 'correctness_bench.py', 'exec')
    (RECIPE / 'correctness_bench.py').write_text(source)
    plan = json.loads((RECIPE / 'benchmark-plan.json').read_text())
    plan['generated']['correctness_bench.py'] = candidate.sha(RECIPE / 'correctness_bench.py')
    plan['performance'] = dict(status='PAUSED', scheduled=False)
    plan['profiling'] = dict(scheduled=False)
    plan['correctness'].update(fresh_processes=2, phase_trace=False, banks=[0, 1, 0, 1],
        failure_handling='collective failure flag; local packet snapshot')
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    print(json.dumps(dict(stage='SENTINEL_CACHEFIX_READY', revision=PIN, base=BASE,
        target=TARGET, kernel_sources='PINNED_UNMODIFIED', performance='PAUSED',
        benchmark_sha256=plan['generated']['bench.py'],
        correctness_bench_sha256=plan['generated']['correctness_bench.py'])), flush=True)


def run(node, repeat):
    bind()
    assert node in (65, 66, 67, 68) and repeat in (1, 2)
    config = dict(case=f'sentinel-32p-bs256-tilexr1216-cachefix-cold{repeat}-mte',
        variant='sentinel', phase='correctness', bs=256, backend='mte', rank=node - 65,
        port=63600 + repeat, domain=2600 + repeat)
    candidate.check_config(config)
    output = ROOT / config['case'] / ('node' + str(node - 65))
    if output.exists():
        assert (output / 'exit').is_file(), 'EXISTING_CACHEFIX_EXECUTION_REQUIRES_READ_ONLY_RECOVERY'
        assert (output / 'exit').read_text().strip() == '0', 'EXISTING_CACHEFIX_FAILURE_NOT_REPLAYED'
        result = candidate.validate_correctness(config, dict(verified_existing=True))
    else:
        result = candidate.correctness(config)
    result.update(node=node, repeat=repeat, revision=PIN, base=BASE, case=config['case'],
        stage='SENTINEL_CACHEFIX_CASE', warmups=0, banks=[0, 1, 0, 1], performance='PAUSED')
    if result.get('status') == 'FAIL':
        failures = []
        for path in sorted(output.glob('rank[0-9][0-9]-failure.json')):
            saved = json.loads(path.read_text())
            failures.append({key: saved[key] for key in
                ('rank', 'iteration', 'bank', 'mismatch', 'nan', 'tail_mismatch', 'bad_packets')})
        result['failures'] = failures[:8]
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--node', type=int, choices=(65, 66, 67, 68))
    parser.add_argument('--repeat', type=int, choices=(1, 2))
    args = parser.parse_args()
    try:
        if args.build:
            build()
        else:
            row = run(args.node, args.repeat)
            print(json.dumps(row), flush=True)
            raise SystemExit(row['exit_code'])
    except Exception as error:
        print('SENTINEL_CACHEFIX_ERROR ' + type(error).__name__ + ': ' + str(error)[:350], file=sys.stderr)
        raise SystemExit(1)
