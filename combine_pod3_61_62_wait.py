"""One bounded polling window; WAITING requests the next window, not a test PASS."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import time
import combine_deploy_ep16 as deploy
import combine_ep16_wait as occupancy
from combine_pod3_61_62_config import HOSTS,SESSION

def main():
    deploy.HOSTS=HOSTS
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports=list(pool.map(occupancy.wait_host,HOSTS))
    ready=all(item.get('safe_to_use') is True for item in reports)
    known=all(item.get('status') in ['idle','busy'] for item in reports)
    state='READY' if ready else ('WAITING' if known else 'INDETERMINATE')
    result={'phase':'occupancy_wait','state':state,'all_idle':ready,'session':SESSION,
            'checked_at_unix':time.time(),'npu_launched':False,
            'hosts':[{key:item[key] for key in ['host','status','safe_to_use','devices','wait','busy_processes','error']
                      if key in item} for item in reports]}
    Path('combine-pod3-61-62-occupancy.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,sort_keys=True))
    # Exit-zero establishes only a successful observation, including WAITING.
    # No caller may launch work unless all_idle is explicitly true.
    return 0 if known else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'phase':'occupancy_wait','state':'INDETERMINATE',
                          'category':type(error).__name__,'npu_launched':False}),file=sys.stderr)
        sys.exit(1)
