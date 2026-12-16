"""绿区EP16性能复测，并导出原版与缓存修复版的16份rank profiling。"""
from pathlib import Path, PurePosixPath
import sys

import tilexr1216_ep16 as driver
from node_cachefix_ep16_perf import PINS, TARGETS


if __name__ == '__main__':
    driver.OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_cachefix_ep16')
    driver.REMOTE = PurePosixPath('/home/cyj/combine32-compare/tilexr1216/cachefix-ep16-perf/recipe')
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('node_sentinel_cachefix.py', 'node_cachefix_ep16_perf.py', 'cachefix_ep16_perf_controller.py')
    driver.NODE_SCRIPT = 'node_cachefix_ep16_perf.py'
    driver.CONTROLLER_SCRIPT = 'cachefix_ep16_perf_controller.py'
    driver.EXPORT_PREFIX = 'cachefix1216-ep16'
    driver.RECIPE_SUBDIR = 'tilexr1216/cachefix-ep16-perf/recipe'
    try:
        raise SystemExit(driver.main())
    except Exception as error:
        print('CACHEFIX_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:600], file=sys.stderr)
        raise SystemExit(1)
