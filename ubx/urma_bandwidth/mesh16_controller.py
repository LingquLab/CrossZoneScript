"""Release competing NPU processes after calibration and before benchmark workers start."""
import json
from pathlib import Path
import sys

from mesh16_helpers import release

hardware = Path(__file__).resolve().parent/'source/dispatch/dispatch-release/tests/hardware'
sys.path.insert(0, str(hardware))
import run_ep16_mesh16 as runner

calibrate = runner.calibrate_local


def calibrate_then_release(args):
    calibrate(args)
    # 校准子进程已经退出，正式 worker 尚未启动；只在这个边界清理其他占用。
    counts = release(tuple(range(16)))
    (args.output/'post-calibration-cleanup.json').write_text(json.dumps(counts))


runner.calibrate_local = calibrate_then_release
if __name__ == '__main__':
    runner.main()
