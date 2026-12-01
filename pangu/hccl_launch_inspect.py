"""Check existing multi-host launch access and current device occupancy before a baseline run."""
from common import report, ssh_script

report('hccl-launch-inspection', ssh_script('ma-2', 'remote_hccl_launch_inspect.py', timeout=25))
for alias in ('ma-0', 'ma-2'):
    report('hccl-launch-occupancy-' + alias,
        {'alias': alias, **ssh_script(alias, 'remote_moonep_idle.py', timeout=25)})
