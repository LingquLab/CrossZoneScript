"""Recover saved capture outcomes and current occupancy after bridge reconnection; never replay work."""
import json

from common import HERE,LOGS,report,ssh_script
import npu_status

saved={}
for name in ('ma-2-remote_pr228_profile_capture.stdout','ma-2-remote_pr228_profile_capture.stderr'):
 path=LOGS/name
 if not path.exists(): continue
 value=path.read_text(encoding='utf-8',errors='replace')
 try:
  obj=json.loads(value)
  saved[name]={'root':obj.get('root'),'runs':[{k:r.get(k) for k in ('mode','status','source_commit','exit_code','timed_out','termination_confirmed','errors')} for r in obj.get('runs',[])]}
 except ValueError:
  saved[name]={'bytes':path.stat().st_size}
targets=[t for t in npu_status.load_config(str(HERE/'env_list.json')) if t.name=='ma-2']
report('pr228-profile-recovery',{'saved_receipt_outputs':saved,
 'inventory':ssh_script('ma-2','remote_pr228_profile_inventory.py',timeout=120),
 'occupancy':npu_status.check_targets(targets,1),'workload_replayed':False})
