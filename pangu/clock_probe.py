from common import HERE, report, ssh_script
import npu_status
from clock_stage_adapter import stage_adapter

arguments=stage_adapter()
targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-0']
occupancy=npu_status.check_targets(targets,1)
report('before-clock-probe',occupancy)
if not occupancy['safe_to_use']: raise RuntimeError('ma-0 is not confirmed idle')
result=ssh_script('ma-0','remote_clock_probe.py',*arguments,timeout=250)
after=npu_status.check_targets(targets,1)
report('clock-probe',{'probe':result,'post_occupancy':after})
if not after['safe_to_use']: raise RuntimeError('ma-0 was not confirmed idle after the clock probe')
