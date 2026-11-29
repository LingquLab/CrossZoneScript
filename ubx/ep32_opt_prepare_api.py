"""Prepare the built candidate, then verify the two-PE RDMA API once."""
import pathlib
import runpy

for entry in ('ep32_rdma_clock_prepare.py', 'ep32_test_rdma_api_ready.py'):
    runpy.run_path(str(pathlib.Path(__file__).with_name(entry)), run_name='__main__')
