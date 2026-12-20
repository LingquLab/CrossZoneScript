"""Wait for the compiled POD3 pair, then run the exact 512-byte Trace candidate."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json
import sys
import time
import combine_ep16_wait as occupancy
import combine_pod3_57665ca_each_profile as profile
from combine_pod3_57665ca_each_prepare import POD3, REVISION


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared = json.loads(Path('combine-pod3-57665ca-each-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['trace_record_bytes']==512 and prepared['trace_ready_stamp_bytes']==128
    assert prepared['revision']==args['revision']==REVISION
    hosts = tuple(prepared['hosts'])
    assert len(hosts)==len(set(hosts))==2 and all(host in POD3 for host in hosts)
    result = {'status':'BLOCKED','reason':'DEVICES_OCCUPIED','revision':REVISION,
              'hosts':list(hosts),'npu_launched':False,'read_only':True,'observations':[]}
    report = Path('combine-pod3-57665ca-each-availability.json')
    for attempt in range(1,4):
        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(occupancy.wait_host,hosts))
        observed = {'attempt':attempt,'utc':datetime.now(timezone.utc).isoformat(),
                    'hosts':states,'all_idle':all(item.get('safe_to_use') is True for item in states)}
        result['observations'].append(observed)
        if observed['all_idle']:
            result['status']='PASS'
            result.pop('reason',None)
            report.write_text(json.dumps(result,indent=2),encoding='utf-8')
            return profile.main()
        if any(item.get('status') not in ('idle','busy') for item in states):
            result['reason']='OCCUPANCY_INDETERMINATE'
            break
        report.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if attempt<3:
            time.sleep(5)
    report.write_text(json.dumps(result,indent=2),encoding='utf-8')
    for observation in result['observations']:
        observation['hosts']=[{key:item[key] for key in ('host','status','safe_to_use','error','wait') if key in item}
                              for item in observation['hosts']]
    print(json.dumps(result,sort_keys=True),file=sys.stderr)
    return 1


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
