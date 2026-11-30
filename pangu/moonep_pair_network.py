"""Check ma-1 reachability to task-owned listeners on ma-0 without touching devices."""
import concurrent.futures
import secrets
from common import report, ssh_script

probe_id = 'network-' + secrets.token_hex(8)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    futures = {alias: pool.submit(ssh_script, alias, 'remote_moonep_pair_network.py',
                                 alias, probe_id, timeout=75) for alias in ('ma-0', 'ma-1')}
    for alias, future in futures.items():
        report('moonep-network-' + alias, future.result())
