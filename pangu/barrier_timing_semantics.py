"""Read timing semantics and retained profiler export timestamps without rerunning training."""
from common import report, ssh_script

report('barrier-timing-semantics', ssh_script('ma-2', 'remote_barrier_timing_semantics.py', timeout=60))
