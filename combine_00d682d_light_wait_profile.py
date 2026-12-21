"""Bounded wait for the same pair, then only the two requested sampling modes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import argparse
import json
import sys
import time
import combine_ep16_wait as occupancy
import combine_00d682d_light_profile as profile
from combine_00d682d_light_prepare import HOSTS,REVISION


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared=json.loads(Path('combine-6162-00d682d-light-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==args['revision']==REVISION and prepared['hosts']==list(HOSTS)
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'npu_launched':False,
            'reason':'DEVICES_OCCUPIED','read_only':True,'observations':[]}
    report=Path('combine-6162-00d682d-light-availability.json')
    for attempt in range(1,4):
        with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
        observed={'attempt':attempt,'utc':datetime.now(timezone.utc).isoformat(),'hosts':states,
                  'all_idle':all(row.get('safe_to_use') is True for row in states)}
        result['observations'].append(observed)
        if observed['all_idle']:
            result['status']='PASS';result.pop('reason',None)
            report.write_text(json.dumps(result,indent=2),encoding='utf-8')
            return profile.main()
        if any(row.get('status') not in ('idle','busy') for row in states):
            result['reason']='OCCUPANCY_INDETERMINATE';break
        report.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if attempt<3:time.sleep(5)
    report.write_text(json.dumps(result,indent=2),encoding='utf-8')
    for observation in result['observations']:
        observation['hosts']=[{key:row.get(key) for key in ('host','status','safe_to_use','error','wait')} for row in observation['hosts']]
    text=json.dumps(result,sort_keys=True);assert len(text.encode())<3800
    print(text,file=sys.stderr);return 1


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','category':type(exc).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)
