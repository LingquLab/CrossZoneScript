"""Run the historical Sentinel EP16 retest and save profiling in green Windows."""
from pathlib import Path, PurePosixPath
import sys

import tilexr1216_ep16 as driver
from node_oldsentinel_ep16 import PINS, TARGETS


if __name__ == '__main__':
    driver.OUTPUT = Path('D:/1-code/261209_mega/profiling/1216_oldsentinel_ep16')
    driver.REMOTE = PurePosixPath('/home/cyj/combine32-compare/oldsentinel1216/ep16/recipe')
    driver.PINS, driver.TARGETS = PINS, TARGETS
    driver.FILES += ('node_oldsentinel_ep16.py', 'oldsentinel_ep16_controller.py')
    driver.NODE_SCRIPT = 'node_oldsentinel_ep16.py'
    driver.CONTROLLER_SCRIPT = 'oldsentinel_ep16_controller.py'
    driver.EXPORT_PREFIX = 'oldsentinel1216-ep16'
    driver.RECIPE_SUBDIR = 'oldsentinel1216/ep16/recipe'
    try:
        raise SystemExit(driver.main())
    except Exception as error:
        print('OLDSENTINEL_EP16_ERROR ' + type(error).__name__ + ': ' + str(error)[:600], file=sys.stderr)
        raise SystemExit(1)
