"""Build one immutable operator-head candidate, then test it only after the build succeeds."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    directory = Path(__file__).resolve().parent
    runpy.run_path(str(directory/'shared24'/'observer_stage.py'), run_name='__main__')
    runpy.run_path(str(directory/'operator_head_run.py'), run_name='__main__')
