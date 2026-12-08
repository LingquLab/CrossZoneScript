import datetime,json,logging
from run_pod94_99 import parse_9499_hosts,check_all_idle
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
report=check_all_idle(entries,u)
print(json.dumps({'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'hosts':[{ 'host':h,'all_8_idle':not states,'non_idle_or_indeterminate':states} for h,states in report.items()],'all_64_idle':not any(report.values()),'test_launched':False}))
