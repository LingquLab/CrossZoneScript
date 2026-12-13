"""Build and run the original 13% prefilled URMA/RDMA overlap experiment once on .79."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys

REVISION='141096b65d69861d89dd1cdf3888d19f5ca7546e'
ROOT='/root/ubx-ep16-urma-'+REVISION[:12]+'-parallel79'

RUN=r'''set -eo pipefail
root=$1
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH=/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json
test -r "$TILEXR_UDMA_ROOTINFO_PATH"
test "$(cat "$root/build-revision")" = 141096b65d69861d89dd1cdf3888d19f5ca7546e
test -x "$root/dispatch-build/ubx_prefilled_dual"
test -s "$root/dispatch-build/ubx_prefilled_dual.o"
test ! -e "$root/prefilled-dual13-trial1"
python3 - <<'NIC'
import json,subprocess
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
 assert r.returncode==0,'NIC resource query failed'
 assert not [x for x in json.loads(r.stdout) if int(x.get('pid',0))>0 and str(x.get('ifname',x.get('dev','hrn5_'))).startswith('hrn5_')],'NIC occupied'
NIC
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_prefilled_dual.py" \
 --worker "$root/dispatch-build/ubx_prefilled_dual" --kernel "$root/dispatch-build/ubx_prefilled_dual.o" \
 --fixture /root/ubx-ep16-urma-79ba0048a265/fixtures/ep16/bs512/expert_ids.bin \
 --output "$root/prefilled-dual13-trial1" --timeout 1800 \
 > "$root/prefilled-dual13-trial1-run.log" 2>&1
'''

QUERY=r'''import collections,hashlib,json,pathlib,re,socket,sys
assert socket.gethostname()=='root-79'
root=pathlib.Path(sys.argv[1]);folder=root/'prefilled-dual13-trial1'
out={'evidence':str(folder),'summary':None,'rank_records':{},'errors':{}}
p=folder/'summary.json'
if p.is_file():out['summary']={k:v for k,v in json.loads(p.read_text()).items() if k!='ranks'}
for rank in range(16):
 p=folder/('rank'+str(rank)+'.jsonl');rows=[json.loads(line) for line in p.read_text().splitlines()] if p.is_file() else []
 info={'records':len(rows),'verified':sum(r.get('verified') is True for r in rows)}
 if rows:
  info['last_round']=rows[-1]['round']
  info['last_queue_status']={name:dict(collections.Counter(str(q.get('status')) for q in rows[-1].get(name+'_queues',[]))) for name in ('urma','rdma')}
 out['rank_records'][str(rank)]=info
for p in [root/'prefilled-dual13-trial1-run.log',*sorted(folder.glob('rank*.log'))]:
 if not p.is_file():continue
 lines=p.read_text(errors='replace').splitlines()
 hits=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[-280:] for line in lines if re.search(r'error|fail|timeout|mismatch|invalid|requires',line,re.I)]
 if hits:out['errors'][p.name]=list(dict.fromkeys(hits[:1]+hits[-1:]))
out['errors']=dict(list(out['errors'].items())[:5])
out['artifacts']={}
for name in ('ubx_prefilled_dual','ubx_prefilled_dual.o'):
 p=root/'dispatch-build'/name
 if p.is_file():out['artifacts'][name]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and args['revision']==REVISION
    here=Path(__file__).resolve().parent
    remote=runpy.run_path(str(here.parent/'operator_full_run.py'))['remote']
    receipt=Path('server79-prefilled-dual13-trial1.green.json')
    assert not receipt.exists(),'execution already attempted; read saved evidence rather than replay'
    state={'host':args['host'],'revision':REVISION,'rdma_percent_requested':13,'reboot':False,'phase':'build'}
    receipt.write_text(json.dumps(state),encoding='utf-8')
    capture=io.StringIO()
    try:
        with redirect_stdout(capture):runpy.run_path(str(here/'stage.py'),run_name='__main__')
        state['phase']='occupancy'
        inventory={'version':1,'defaults':{'user':'root','devices':list(range(16)),
                   'probe_timeout_seconds':35},'environments':[{'name':'server79','host':'90.90.93.79'}]}
        env=Path('server79-dual13-env-list.json');env.write_text(json.dumps(inventory),encoding='utf-8')
        checked=subprocess.run([sys.executable,str(here.parent/'npu_status_check.py'),str(env)],capture_output=True,timeout=50)
        Path('server79-dual13-occupancy.green.log').write_bytes(checked.stdout+checked.stderr)
        assert checked.returncode==0 and json.loads(checked.stdout)['safe_to_use'],'NPU busy or indeterminate'
        state['phase']='test'
        receipt.write_text(json.dumps(state),encoding='utf-8')
        executed=remote(args['host'],['bash','-s','--',ROOT],RUN.encode(),timeout=2100)
        Path('server79-dual13-run.green.log').write_bytes(executed.stdout+executed.stderr)
        state['remote_exit']=executed.returncode
        saved=remote(args['host'],['python3','-I','-',ROOT],QUERY.encode(),timeout=90)
        Path('server79-dual13-saved.green.log').write_bytes(saved.stdout+saved.stderr)
        assert saved.returncode==0,'saved evidence read failed'
        state.update(json.loads(saved.stdout))
        state['test_passed']=executed.returncode==0 and state['summary'] is not None
        if state['test_passed']:
            assert state['summary']['rdma_percent_requested']==13
            assert all(row['records']==61 and row['verified']==61 for row in state['rank_records'].values())
        state['phase']='complete' if state['test_passed'] else 'failed'
    except (Exception,SystemExit) as error:
        state.update(test_passed=False,error_type=type(error).__name__)
    finally:
        Path('server79-dual13-stage.green.log').write_text(capture.getvalue(),encoding='utf-8')
    receipt.write_text(json.dumps(state),encoding='utf-8')
    text=json.dumps(state,separators=(',',':'));assert len(text.encode())<11000
    print(text)
    return 0 if state.get('test_passed') else 10


if __name__=='__main__':
    raise SystemExit(main())
