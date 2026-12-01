"""Prepare the official HCCL baseline binary privately on ma-2 without launching a collective."""
from common import report, ssh_script

report('hccl-private-build', ssh_script('ma-2', 'remote_hccl_prepare.py', timeout=280))
