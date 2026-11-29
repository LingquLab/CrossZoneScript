"""Build the pinned probe first, then run the two-peer single/SGL verification."""
import pathlib
import runpy

directory = pathlib.Path(__file__).parent
runpy.run_path(str(directory / 'ep32_build_rdma_api.py'), run_name='__main__')
runpy.run_path(str(directory / 'ep32_test_rdma_api.py'), run_name='__main__')
