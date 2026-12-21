"""Wait for an idle authorized POD3 pair; never launch or terminate a workload."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import sys
import time
from i5_common import REVISION,PREFERRED_HOSTS,prelude,remote_program

PROBE=r'''import json,subprocess,sys
config={'version':1,'defaults':{'devices':list(range(8)),'probe_timeout_seconds':12},
    'environments':[{'name':'pod3-local','ssh':'local'}]}
query=subprocess.run([sys.executable,'-c',checker,'-'],input=json.dumps(config),capture_output=True,text=True,timeout=25)
result={'host':host,'occupancy':'indeterminate','safe_to_use':False,'npu_launched':False}
try:
    data=json.loads(query.stdout)
    devices=data['environments'][0]['devices']
    result.update(occupancy=data['status'],safe_to_use=data['safe_to_use'],
        idle_devices=[d['id'] for d in devices if d['state']=='idle'],
        busy_devices=[d['id'] for d in devices if d['state']=='busy'],
        indeterminate_devices=[d['id'] for d in devices if d['state']=='indeterminate'])
    assert [d['id'] for d in devices]==list(range(8)),'DEVICE_SET'
    assert (query.returncode==0)==(data['safe_to_use'] is True),'STATUS_CONTRACT'
except Exception:
    result.update(occupancy='indeterminate',safe_to_use=False)
print('I5_IDLE_PROBE '+json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    start=time.monotonic();deadline=start+120
    report={'revision':REVISION,'npu_launched':False,'wait_window_seconds':120,'interval_seconds':5,'pair_found':False,'observations':[]}
    while True:
        def probe(host):return remote_program(host,prelude(host=host,checker=checker)+PROBE,'I5_IDLE_PROBE ',40)
        with ThreadPoolExecutor(max_workers=8) as pool:states=list(pool.map(probe,PREFERRED_HOSTS))
        eligible=[row['host'] for row in states if row.get('occupancy')=='idle' and row.get('safe_to_use') is True]
        report['observations'].append({'elapsed_seconds':round(time.monotonic()-start,3),'hosts':states})
        report.update(hosts=states,selected_hosts=eligible[:2],pair_found=len(eligible)>=2)
        Path('i5-18067c4-idle-wait.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        if report['pair_found'] or time.monotonic()>=deadline:break
        time.sleep(min(5,max(0,deadline-time.monotonic())))
    report['elapsed_seconds']=round(time.monotonic()-start,3)
    report['polls']=len(report['observations'])
    report['outcome']='PAIR_OBSERVED_IDLE' if report['pair_found'] else 'NO_IDLE_PAIR_WITHIN_WINDOW'
    Path('i5-18067c4-idle-wait.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    output={k:v for k,v in report.items() if k!='observations'}
    print(json.dumps(output,separators=(',',':')))


if __name__=='__main__':
    sys.exit(main())
