"""Observe .59/.61 availability for up to three bounded checks; launch nothing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
import time
import combine_ep16_wait as occupancy

HOSTS = ('7.248.102.59', '7.248.102.61')


def main():
    result = {'status':'BLOCKED','hosts':list(HOSTS),'read_only':True,
              'npu_launched':False,'observations':[]}
    for attempt in range(1,4):
        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(occupancy.wait_host, HOSTS))
        observed = {'attempt':attempt,'utc':datetime.now(timezone.utc).isoformat(),
                    'hosts':states,'all_idle':all(item.get('safe_to_use') is True for item in states)}
        result['observations'].append(observed)
        Path('combine-5961-idle-observations.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        if observed['all_idle']:
            result['status'] = 'PASS'
            break
        if any(item.get('status') not in ('idle','busy') for item in states):
            result['reason'] = 'OCCUPANCY_INDETERMINATE'
            break
        if attempt < 3:
            time.sleep(5)
    Path('combine-5961-idle-observations.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact = {key:value for key,value in result.items() if key != 'observations'}
    compact['observations'] = [{
        'attempt':item['attempt'],'utc':item['utc'],'all_idle':item['all_idle'],
        'hosts':[{key:host[key] for key in ('host','status','safe_to_use','wait','error') if key in host}
                 for host in item['hosts']]} for item in result['observations']]
    print(json.dumps(compact,sort_keys=True),file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
