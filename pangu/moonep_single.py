"""Validate the single-host Dispatch case on ma-2 and retain ownership/cleanup evidence."""
from common import report,ssh_script

before=ssh_script('ma-2','remote_moonep_idle.py',timeout=30)
report('moonep-single-before',before)
assert before['safe_to_use'], 'ma-2 is not confirmed idle'
try:
 result=ssh_script('ma-2','remote_moonep_single.py',timeout=480)
 report('moonep-single',result)
finally:
 after=ssh_script('ma-2','remote_moonep_idle.py',timeout=30)
 report('moonep-single-after',after)
assert after['safe_to_use'], 'ma-2 occupancy is not confirmed idle after the run'
