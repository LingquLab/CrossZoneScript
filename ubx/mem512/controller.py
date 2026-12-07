"""Run the unchanged historical MEM data path with only the requested size."""
import json
from pathlib import Path
import sys
from mesh16_helpers import release

hardware = Path(__file__).resolve().parent/'source/dispatch/dispatch-release/tests/hardware'
sys.path.insert(0, str(hardware))
import run_ep16_first_hop as runner

calibrate = runner.calibrate_local

def calibrate_then_release(build, install, devices, hosts, port, directory):
    calibrate(build, install, devices, hosts, port, directory)
    # 校准完成后再次清理占用，此时尚未启动正式测试进程。
    counts = release(tuple(range(16)))
    (directory.parent/'post-calibration-cleanup.json').write_text(json.dumps(counts))

runner.calibrate_local = calibrate_then_release
runner.token_counts = lambda args: (512,)
if __name__ == '__main__':
    runner.main()
