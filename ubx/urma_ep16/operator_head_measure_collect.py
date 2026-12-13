"""Build a CQ measurement candidate and collect the last attempt, including timed-out CQ points.

An observed test failure remains explicit in output. Missing measurements or failed
build/transfer still fail this collection task; no rerun or device reset is performed.
"""
from pathlib import Path
import json
import runpy

if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    runpy.run_path(str(folder/'shared24/observer_stage.py'), run_name='__main__')
    test_exit = 0
    try:
        runpy.run_path(str(folder/'operator_head_run.py'), run_name='__main__')
    except SystemExit as result:
        if result.code not in (None, 0, 10):
            raise
        test_exit = result.code or 0
    runpy.run_path(str(folder/'operator_head_trace_collect.py'), run_name='__main__')
    print(json.dumps({'measurement_collected': True, 'validation_passed': test_exit == 0,
                      'test_exit': test_exit, 'rerun': False}))
