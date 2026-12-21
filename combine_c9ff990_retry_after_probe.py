"""Recheck the transient occupancy failure before the unlaunched c9ff990 run."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import json
import sys
import combine_ep16_correctness as runner
import combine_pod3_c9ff990_each_wait_profile as waiting
from combine_each_occupancy_diagnostic import REMOTE

REVISION='c9ff990497a45de5e06e658488e5e6767f80e101'


def main():
    prepared=json.loads(Path('combine-pod3-c9ff990-each-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==REVISION
    hosts=tuple(prepared['hosts']);assert hosts==('7.248.102.61','7.248.102.62')
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    def probe(host):
        program='host='+repr(host)+'\nchecker='+repr(checker)+'\n'+REMOTE
        return runner.remote_program(host,program,'CZD_EACH_OCCUPANCY_DIAGNOSTIC ',65)
    with ThreadPoolExecutor(max_workers=2) as pool:observations=list(pool.map(probe,hosts))
    result={'status':'PASS','read_only':True,'npu_launched':False,'revision':REVISION,
            'subject_task':'combine-pod3-c9ff990-each-profile-20261221',
            'utc':datetime.now(timezone.utc).isoformat(),'hosts':observations}
    known=all(row.get('host')==host and row.get('read_only') is True and row.get('npu_launched') is False
              and row.get('occupancy') in ('idle','busy') and len(row.get('devices',[]))==8
              and all(d.get('state') in ('idle','busy') for d in row['devices'])
              for host,row in zip(hosts,observations))
    if not known:result.update(status='BLOCKED',reason='OCCUPANCY_STILL_INDETERMINATE')
    Path('combine-c9ff990-occupancy-recovery-20261221.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    if not known:
        compact={**result,'hosts':[{key:row.get(key) for key in ('host','occupancy','checker_exit_code','checker_error_code','checker_error_signals','devices','format_queries')} for row in observations]}
        text=json.dumps(compact,sort_keys=True);assert len(text.encode())<3500
        print(text,file=sys.stderr)
        return 1
    # Busy is never treated as idle: the unchanged waiting controller still
    # waits for every device and repeats its gate immediately before each phase.
    return waiting.main()


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','category':type(exc).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)
