"""Build/test one operator-head candidate, then collect its final named timeline."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    for name in ('operator_head_build_run.py', 'operator_head_trace_collect.py'):
        try:
            runpy.run_path(str(folder/name), run_name='__main__')
        except SystemExit as result:
            if result.code not in (None, 0):
                raise
