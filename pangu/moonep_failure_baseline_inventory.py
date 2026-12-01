"""Check current occupants and retained qualification records after the exact failed two-host run."""
import concurrent.futures
from common import report, ssh_script

with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    jobs = {(alias, kind): pool.submit(ssh_script, alias, script, timeout=65)
            for alias in ('ma-0', 'ma-2')
            for kind, script in [('occupants', 'remote_npu_process_identity.py'),
                                 ('baseline', 'remote_moonep_baseline_inventory.py')]}
    for (alias, kind), future in jobs.items():
        report('moonep-failure-' + alias + '-' + kind, {'alias': alias, **future.result()})
