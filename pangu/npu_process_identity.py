"""Inspect the occupants of the two recently busy hosts without stopping any workload."""
import concurrent.futures
from common import report, ssh_script

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    futures = {alias: pool.submit(ssh_script, alias, 'remote_npu_process_identity.py', timeout=55)
               for alias in ('ma-1', 'ma-2')}
    for alias, future in futures.items():
        report('npu-process-identity-' + alias, {'alias': alias, **future.result()})
