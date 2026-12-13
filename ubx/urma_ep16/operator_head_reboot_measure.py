"""Confirm the requested server184 reboot, then rerun and collect the pinned CQ measurement."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    runpy.run_path(str(folder/'operator_head_reboot184.py'), run_name='__main__')
    runpy.run_path(str(folder/'operator_head_measure_collect.py'), run_name='__main__')
