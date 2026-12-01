"""Read retained evidence for the previously observed ma-0 TileXR job."""
from common import report, ssh_script

report('ma0-ccu-history', ssh_script('ma-0', 'remote_ccu_history.py', timeout=70))
