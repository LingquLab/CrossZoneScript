"""Prepare a private two-host Dispatch case and verify CPU connectivity on ma-0 and ma-1."""
import concurrent.futures
import secrets
from common import LOGS, report, ssh_script

launch_id = 'pair-' + secrets.token_hex(8)
(LOGS / 'moonep-pair-latest-id.txt').write_text(launch_id, encoding='utf-8')
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    futures = {alias: pool.submit(ssh_script, alias, 'remote_moonep_pair_prepare.py',
                                 alias, launch_id, timeout=120) for alias in ('ma-0', 'ma-1')}
    for alias, future in futures.items():
        report('moonep-pair-prepared-' + alias, future.result())
for alias in ('ma-0', 'ma-1'):
    report('moonep-pair-occupancy-' + alias,
           {'alias': alias, **ssh_script(alias, 'remote_moonep_idle.py', timeout=30)})
