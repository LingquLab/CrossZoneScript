"""Prepare per-host private RootInfo files and report current occupancy without starting workers."""
from common import report, ssh_script

for alias in ('ma-2', 'ma-0', 'ma-1'):
    prepared = ssh_script(alias, 'remote_moonep_prepare_rootinfo.py', alias, timeout=100)
    report('moonep-rootinfo-prepared-' + alias, prepared)
    report('moonep-occupancy-' + alias,
           {'alias': alias, **ssh_script(alias, 'remote_moonep_idle.py', timeout=30)})
