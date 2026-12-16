"""绿区构建融合候选，完成三版 EP16 对照并保存逐 rank profiling。"""
import argparse
import json
from pathlib import Path, PurePosixPath
import sys

import tilexr1216_ep16 as driver
import tilexr_reduce1216 as builder
from node_castfuse_build import PIN
from node_castfuse_ep16 import PINS, TARGETS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_castfuse_ep16')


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
    builder.REMOTE = PurePosixPath('/home/cyj/combine32-compare/castfuse1216/build/recipe')
    builder.SOURCE_BRANCH = 'codex/megamoe-combine-sentinel-nosync'
    builder.NODE_BUILD_SCRIPT = 'node_castfuse_build.py'
    builder.FILES += ('node_castfuse_build.py',)
    if phase in ('all', 'build'):
        code = builder.build()
        if code or phase == 'build':
            return code
    driver.OUTPUT = OUTPUT
    driver.REMOTE = PurePosixPath('/home/cyj/combine32-compare/castfuse1216/ep16/recipe')
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('node_castfuse_build.py', 'node_castfuse_ep16.py', 'castfuse_ep16_controller.py')
    driver.NODE_SCRIPT = 'node_castfuse_ep16.py'
    driver.CONTROLLER_SCRIPT = 'castfuse_ep16_controller.py'
    driver.EXPORT_PREFIX = 'castfuse1216-ep16'
    driver.RECIPE_SUBDIR = 'castfuse1216/ep16/recipe'
    # --run 包含首次配方准备；已准备后的后续调用复用原有节点与进度。
    mode = 'export' if phase == 'export' else 'run' if (OUTPUT / 'setup-receipt.json').exists() else 'all'
    request = OUTPUT / 'driver-args.json'
    request.write_text(json.dumps(dict(phase=mode)), encoding='utf-8')
    sys.argv = ['castfuse_ep16.py', '--args-file', str(request)]
    code = driver.main()
    summary_path = OUTPUT / 'summary.json'
    if code == 0 and summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        values = {row['variant']: row['p50_us'] for row in summary['performance']}
        if set(values) == set(PINS):
            summary['comparisons'] = [dict(candidate=variant, baseline=baseline,
                p50_delta_us=values[variant] - values[baseline],
                p50_delta_percent=100 * (values[variant] / values[baseline] - 1))
                for variant, baseline in (('sentinel', 'original'), ('fused', 'original'), ('fused', 'sentinel'))]
            summary_path.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
            print(json.dumps(dict(stage='CASTFUSE_EP16_COMPARISONS',
                root=str(OUTPUT), comparisons=summary['comparisons'])), flush=True)
    return code


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('CASTFUSE_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:600], file=sys.stderr)
        raise SystemExit(1)
