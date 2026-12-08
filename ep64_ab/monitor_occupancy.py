import datetime,json,logging,pathlib,time
from run_pod94_99 import parse_9499_hosts,check_all_idle
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
state=pathlib.Path.cwd()/'occupancy-monitor.json'
deadline=time.monotonic()+7200
checks=0; consecutive_idle=0
while time.monotonic()<deadline:
 checks+=1
 try:
  occupancy=check_all_idle(entries,u)
  idle=not any(occupancy.values())
  report={'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':checks,'all_64_idle':idle,'hosts':[{'host':h,'all_8_idle':not v,'non_idle_or_indeterminate':v} for h,v in occupancy.items()],'tests_started':False}
 except Exception as exc:
  idle=False
  report={'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':checks,'all_64_idle':False,'probe_error_type':type(exc).__name__,'tests_started':False}
 consecutive_idle=consecutive_idle+1 if idle else 0
 report['consecutive_idle_checks']=consecutive_idle
 temp=state.with_suffix('.tmp');temp.write_text(json.dumps(report),encoding='utf-8');temp.replace(state)
 if consecutive_idle>=2:
  report['monitor_status']='ALL_IDLE_CONFIRMED'
  state.write_text(json.dumps(report),encoding='utf-8')
  print(json.dumps(report));break
 time.sleep(min(60,max(0,deadline-time.monotonic())))
else:
 report['monitor_status']='MONITOR_WINDOW_EXPIRED'
 state.write_text(json.dumps(report),encoding='utf-8')
 print(json.dumps(report))
