"""Keep waiting when an NPU occupancy probe does not produce a usable answer."""
import runpy
import subprocess
import sys
from pathlib import Path

suite = Path(sys.argv.pop(1)).resolve()
sys.path.insert(0, str(suite.parents[2]))
from perf_suite.common import benchmark

device_idle = benchmark.device_idle
reported = set()


def probe(device):
    try:
        return device_idle(device)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, ValueError) as error:
        if device not in reported:
            print(f"device {device} occupancy unknown ({type(error).__name__}); still waiting", flush=True)
            reported.add(device)
        return False


benchmark.device_idle = probe
runpy.run_path(str(suite), run_name="__main__")
