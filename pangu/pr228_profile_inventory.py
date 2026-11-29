"""Read latest saved profile structure; no workload or source mutation."""
from common import report,ssh_script
report('pr228-profile-inventory',ssh_script('ma-2','remote_pr228_profile_inventory.py',timeout=120))
