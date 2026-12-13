"""Download retained BS512 traces and decode named timelines without another device run."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    runpy.run_path(str(folder/'operator_head_trace_download.py'), run_name='__main__')
    runpy.run_path(str(folder/'operator_head_trace_convert.py'), run_name='__main__')
