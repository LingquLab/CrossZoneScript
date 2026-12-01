"""Read installed HCCL Test build prerequisites while shared device work remains untouched."""
from common import report, ssh_script

report('hccl-tool-inspection', ssh_script('ma-2', 'remote_hccl_tool_inspect.py', timeout=40))
