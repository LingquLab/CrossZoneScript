"""Resume one baseline after disarming the cancelled r03, with a five-second gate."""
import argparse
import json
from pathlib import Path
import sys
from check_pod import REMOTE_PROBE_SOURCE
from prepare import jump
from monitor import program
from pause import NODE, JUMP

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['run']=='dispatch-3a04090e-r04'
    before=jump(args,REMOTE_PROBE_SOURCE,80)
    assert len(before['nodes'])==8 and all(n['identity_verified'] for n in before['nodes'])
    node=Path(__file__).with_name('worker.py').read_text().split('def worker(c):')[0]+NODE.replace(
        "run='dispatch-3a04090e-r02'","run='dispatch-3a04090e-r03'")
    prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
    stopped=jump(args,prefix+'node='+repr(node)+'\n'+JUMP,55)
    if len(stopped)!=8 or not all(r['stop'] and r['remaining']==0 for r in stopped):
        print(json.dumps(dict(state='PREVIOUS_CLEANUP_UNCONFIRMED',nodes=stopped)),file=sys.stderr)
        sys.exit(1)
    report=jump(args,program(args),1600)
    report['previous_owned_remaining']=[r['remaining'] for r in stopped]
    report['previous_launched']=[r['launched'] for r in stopped]
    ok=report['state'] in ['PASS','WAITING_IDLE_WINDOW_ENDED']
    if report['state']=='PASS':
        assert len(report['relative_ns'])==64 and report['owned_remaining']==[0]*8
    print(json.dumps(report,separators=(',',':')),file=sys.stdout if ok else sys.stderr)
    sys.exit(0 if ok else 1)
