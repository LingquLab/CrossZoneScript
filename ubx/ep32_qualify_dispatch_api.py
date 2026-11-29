"""Build, qualify the real SHMEM queue APIs, then verify full native-Host EP32 dispatch."""
import pathlib
import runpy

directory = pathlib.Path(__file__).parent
for name in ('ep32_build_rdma_api.py', 'ep32_test_rdma_api.py', 'ep32_test_dispatch_api.py'):
    runpy.run_path(str(directory / name), run_name='__main__')
