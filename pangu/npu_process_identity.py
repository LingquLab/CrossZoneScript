"""Identify occupants on all three requested hosts without stopping or starting workloads."""
import concurrent.futures
import json
from common import report, ssh_script

hosts = []
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    futures = {alias: pool.submit(ssh_script, alias, 'remote_npu_process_identity.py', timeout=55)
               for alias in ('ma-0', 'ma-1', 'ma-2')}
    for alias, future in futures.items():
        result = {'alias': alias, **future.result()}
        for process in result['processes'] + result['ancestors']:
            process.pop('cpu_seconds', None)
            process.pop('uid', None)
        hosts.append(result)
result = {'read_only': True, 'workloads_launched': False, 'processes_signalled': False,
          'environments': hosts}
assert len(json.dumps(result).encode()) < 62000, 'Detailed process metadata retained in per-host captures'
report('npu-process-identity-all', result)
