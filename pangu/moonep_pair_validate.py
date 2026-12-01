"""Prepare two hosts, wait a bounded time for idle cards, then validate sixteen Dispatch ranks."""
import concurrent.futures
import secrets
import time
from common import LOGS, report, ssh_script

aliases = ('ma-0', 'ma-2')
launch_id = 'pair-' + secrets.token_hex(8)
(LOGS / 'moonep-pair-latest-id.txt').write_text(launch_id, encoding='utf-8')
state = {'launch_id': launch_id, 'aliases': list(aliases), 'status': 'PREPARING', 'workload_launched': False}
report('moonep-pair-validation', state)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    prepared = {alias: pool.submit(ssh_script, alias, 'remote_moonep_pair_prepare.py',
                                  alias, launch_id, timeout=120) for alias in aliases}
    for alias, future in prepared.items():
        report('moonep-pair-prepared-' + alias, future.result())
    deadline = time.monotonic() + 120
    observations = []
    while True:
        checks = {alias: pool.submit(ssh_script, alias, 'remote_moonep_idle.py', timeout=30)
                  for alias in aliases}
        occupancy = {alias: future.result() for alias, future in checks.items()}
        observations.append(occupancy)
        if all(value['safe_to_use'] for value in occupancy.values()):
            break
        if time.monotonic() >= deadline:
            state.update(status='BLOCKED', reason='assigned_devices_busy_or_unknown',
                         occupancy=occupancy, polls=len(observations))
            report('moonep-pair-validation', state)
            raise SystemExit(1)
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    state.update(status='RUNNING', workload_launched=True, occupancy_before=occupancy)
    report('moonep-pair-validation', state)
    runs = {alias: pool.submit(ssh_script, alias, 'remote_moonep_pair_run.py',
                              alias, launch_id, timeout=560) for alias in aliases}
    nodes = {}
    for alias, future in runs.items():
        try:
            nodes[alias] = future.result()
        except Exception as error:
            saved = ssh_script(alias, 'remote_moonep_pair_read.py', alias, launch_id, timeout=30)
            nodes[alias] = saved['result'] or {'status': 'UNKNOWN', 'error': type(error).__name__}
        report('moonep-pair-node-' + alias, nodes[alias])
    after = {alias: pool.submit(ssh_script, alias, 'remote_moonep_idle.py', timeout=30)
             for alias in aliases}
    occupancy_after = {alias: future.result() for alias, future in after.items()}
passed = all(node['status'] == 'PASS' for node in nodes.values())
passed = passed and all(value['safe_to_use'] for value in occupancy_after.values())
state.update(status='PASS' if passed else 'FAIL', nodes=nodes, occupancy_after=occupancy_after)
report('moonep-pair-validation', state)
raise SystemExit(0 if passed else 1)
