"""Read only related cache/work experiment metadata on ma-0."""
from common import report, ssh_script
report('ma0-ccu-history-inventory', ssh_script('ma-0', 'remote_ccu_history_inventory.py', timeout=70))
