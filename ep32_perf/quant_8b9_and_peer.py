import concurrent.futures
import runpy
import pathlib

def call(name):
    scope=runpy.run_path(str(pathlib.Path(__file__).with_name(name)))
    scope['main']()

if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(call, name) for name in ['quant_peer_only_readonly.py','run_quant_8b9_local.py']]
        for task in tasks:
            task.result()
