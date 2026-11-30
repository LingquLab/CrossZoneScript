"""Inspect saved MoonEP errors and finish the independently requested profile analysis without NPU work."""
from common import report,ssh_script

report('moonep-rank-diagnosis',ssh_script('ma-2','remote_moonep_failure_read.py',timeout=45))
report('profile-alignment-export',ssh_script('ma-2','remote_profile_alignment_export.py',timeout=240))
for alias in ('ma-0','ma-1'):
 report('moonep-two-host-idle-'+alias,{'alias':alias,**ssh_script(alias,'remote_moonep_idle.py',timeout=30)})
