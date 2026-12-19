"""Check the current state once; run the prepared evidence probe only if idle."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_ep16_wait as occupancy
import combine_6364_trace_probe as probe

original=occupancy.CODE
occupancy.CODE=original.replace("'--wait-timeout', '120'","'--wait-timeout', '0'")
with ThreadPoolExecutor(max_workers=2) as pool:
    states=list(pool.map(occupancy.wait_host,['7.248.102.63','7.248.102.64']))
occupancy.CODE=original
Path('combine-6364-latest-occupancy.json').write_text(json.dumps(states,indent=2),encoding='utf-8')
if all(item.get('safe_to_use') for item in states):
    sys.exit(probe.main())
print(json.dumps({'status':'BLOCKED','reason':'DEVICES_NOT_IDLE','npu_launched':False,
                  'hosts':[{'host':item['host'],'status':item.get('status'),
                            'busy_processes':item.get('busy_processes',[])} for item in states]}),file=sys.stderr)
sys.exit(1)
