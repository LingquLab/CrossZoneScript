from common import report, ssh_script

report('barrier-effective-flags',ssh_script('ma-0','remote_barrier_flags.py',timeout=60))
