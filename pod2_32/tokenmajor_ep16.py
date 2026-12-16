"""Build Step 1, measure it against fused Sentinel, and collect green profiling."""
import argparse
import json
from pathlib import Path, PurePosixPath
import sys

import tilexr1216_ep16 as driver
import tilexr_reduce1216 as builder
from node_tokenmajor_build import PIN
from node_tokenmajor_ep16 import PINS, TARGETS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_tokenmajor_ep16')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params) <= {'phase'}
    phase = params.get('phase', 'all')
    assert phase in ('all', 'build', 'run', 'export')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    builder.PIN, builder.OUTPUT = PIN, OUTPUT
    builder.REMOTE = PurePosixPath('/home/cyj/combine32-compare/tokenmajor1216/build/recipe')
    builder.SOURCE_BRANCH = 'codex/megamoe-combine-sentinel-nosync-token-major'
    builder.NODE_BUILD_SCRIPT = 'node_tokenmajor_build.py'
    builder.FILES += ('node_tokenmajor_build.py',)
    if phase in ('all', 'build'):
        code = builder.build()
        if code or phase == 'build':
            return code
    driver.OUTPUT = OUTPUT
    driver.REMOTE = PurePosixPath('/home/cyj/combine32-compare/tokenmajor1216/ep16/recipe')
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('node_tokenmajor_build.py', 'node_tokenmajor_ep16.py', 'tokenmajor_ep16_controller.py')
    driver.NODE_SCRIPT = 'node_tokenmajor_ep16.py'
    driver.CONTROLLER_SCRIPT = 'tokenmajor_ep16_controller.py'
    driver.EXPORT_PREFIX = 'tokenmajor1216-ep16'
    driver.RECIPE_SUBDIR = 'tokenmajor1216/ep16/recipe'
    mode = 'export' if phase == 'export' else 'run' if (OUTPUT / 'setup-receipt.json').exists() else 'all'
    request = OUTPUT / 'driver-args.json'
    request.write_text(json.dumps(dict(phase=mode)), encoding='utf-8')
    sys.argv = ['tokenmajor_ep16.py', '--args-file', str(request)]
    code = driver.main()
    path = OUTPUT / 'summary.json'
    if code == 0 and path.exists():
        summary = json.loads(path.read_text(encoding='utf-8'))
        values = {row['variant']: row['p50_us'] for row in summary['performance']}
        if set(values) == set(PINS):
            comparison = dict(candidate='tokenmajor', baseline='baseline',
                p50_delta_us=values['tokenmajor'] - values['baseline'],
                p50_delta_percent=100 * (values['tokenmajor'] / values['baseline'] - 1))
            summary['comparisons'] = [comparison]
            path.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
            print(json.dumps(dict(stage='TOKENMAJOR_STEP1_EP16_COMPARISON', root=str(OUTPUT),
                revisions=PINS, comparison=comparison, next_step='User decides whether to retain Step 1; do not run Step 2')), flush=True)
    return code


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('TOKENMAJOR_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:600], file=sys.stderr)
        raise SystemExit(1)
