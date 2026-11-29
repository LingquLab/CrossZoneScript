"""Collect independent static callpaths and retained runtime flags in one read-only phase."""
import concurrent.futures
import json
import sys

from common import HERE, report, run, ssh_script

def static_paths():
    return json.loads(run([sys.executable,str(HERE/'barrier_callpaths.py')],'barrier-callpaths-command',timeout=60))
def runtime_flags():
    return ssh_script('ma-0','remote_barrier_flags.py',timeout=60)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    static=pool.submit(static_paths)
    runtime=pool.submit(runtime_flags)
    result={'callpaths':static.result(),'retained_run':runtime.result()}
report('barrier-focus',result)
