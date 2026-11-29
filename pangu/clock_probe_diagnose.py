from common import HERE, report, ssh_script
import npu_status

targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-0']
report('clock-probe-diagnosis',{'saved':ssh_script('ma-0','remote_clock_probe_diagnose.py',timeout=45),
                               'occupancy':npu_status.check_targets(targets,1)})
