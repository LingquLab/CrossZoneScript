"""Read-only occupancy watch; no kernel launches and no process signals."""
import json,runpy,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-urma-topology-validation-2130f90-host81-v1')
check=runpy.run_path(str(root/'scripts/health.py'))['check_cards_idle']
run=root/('idle-watch-'+str(time.time_ns()));run.mkdir()
started=time.monotonic();deadline=started+1800;stable_since=None;checks=0
out=dict(status='WAITING_FOR_IDLE',read_only=True,device_launch=False,test_reexecuted=False,run=str(run),required_stable_idle_s=120)
while True:
 state=check();checks+=1;now=time.monotonic()
 if state.get('idle16'):
  if stable_since is None:stable_since=now
 else:stable_since=None
 stable=0 if stable_since is None else now-stable_since
 out.update(checks=checks,elapsed_s=round(now-started,1),stable_idle_s=round(stable,1),current_health=state)
 if state.get('ok')!=16:out['status']='HEALTH_NOT_READY'
 elif stable>=120:out['status']='STABLE_IDLE'
 elif now>=deadline:out['status']='WAITING_FOR_IDLE'
 (run/'receipt.json').write_text(json.dumps(out,indent=2))
 if out['status'] in ('HEALTH_NOT_READY','STABLE_IDLE') or now>=deadline:break
 time.sleep(min(15,deadline-now))
print(json.dumps(out,ensure_ascii=True,separators=(',',':')))
