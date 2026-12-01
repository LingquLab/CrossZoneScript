"""Read the discovered HCCL CCU receipt and host identity only."""
import concurrent.futures
from common import report, ssh_script
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    futures = [pool.submit(ssh_script, host, 'remote_ccu_qualification_history.py', host, timeout=55)
               for host in ('ma-0', 'ma-1', 'ma-2')]
    results = [f.result() for f in futures]
report('ccu-qualification-history', {'read_only': True, 'workloads_launched': False, 'hosts': results})
