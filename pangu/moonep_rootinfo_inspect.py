"""Inspect each local RootInfo format before changing the task's startup configuration."""
from common import report,ssh_script
for alias in ('ma-2','ma-0','ma-1'):
 report('moonep-rootinfo-'+alias,{'alias':alias,**ssh_script(alias,'remote_moonep_rootinfo_inspect.py',timeout=45)})
