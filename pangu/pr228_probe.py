"""Run the public tick API test only after all eight ma-2 devices are confirmed idle."""
from common import HERE,report,ssh_script
import npu_status

targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-2']
before=npu_status.check_targets(targets,1)
report('pr228-probe-before',before)
assert before['safe_to_use'], 'ma-2 is not confirmed idle'
try:
 result=ssh_script('ma-2','remote_pr228_probe.py',timeout=250)
 report('pr228-probe',result)
finally:
 after=npu_status.check_targets(targets,1)
 report('pr228-probe-after',after)
assert after['safe_to_use'], 'ma-2 is not confirmed idle after the probe'
