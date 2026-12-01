"""Compare retained CCU send evidence across all three hosts, without workloads."""
import concurrent.futures
import json
from common import report, ssh_script

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    futures = {host: pool.submit(ssh_script, host, 'remote_ccu_history_hosts.py', host,
                                 timeout=70) for host in ('ma-0', 'ma-1', 'ma-2')}
    results = [f.result() for f in futures.values()]
result = {'read_only': True, 'workloads_launched': False, 'processes_signalled': False,
          'hosts': results, 'note': 'Shared work files do not establish execution host; use recorded hostname.'}
assert len(json.dumps(result).encode()) < 62000
report('ccu-send-history-three-hosts', result)
