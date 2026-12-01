"""Analyze the saved original-barrier run without replaying model training."""
from common import report, ssh_script

report('barrier-profile-analysis', ssh_script('ma-2', 'remote_barrier_profile_analysis.py', timeout=200))
