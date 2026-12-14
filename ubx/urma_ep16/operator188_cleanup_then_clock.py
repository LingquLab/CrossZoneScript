"""按授权清理已核对身份的.188阻塞进程，复查空闲后运行新的独立校时trial。"""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys

CLEANUP=r'''import json,os,pathlib,signal,socket,sys,time
assert socket.gethostname()=='root-188'
request=json.loads(sys.argv[1]);expected=request['processes']
assert expected and len(expected)<=32
expected_exe='/home/w00561424/9.3.0/cann-9.3.0/tools/hccl_test/bin/all_reduce_test'
assert all(type(row['pid']) is int and row['pid']>1 and row['starttime']=='700440' for row in expected)
def identity(pid):
    folder=pathlib.Path('/proc')/str(pid)
    try:
        fields=(folder/'stat').read_text().rsplit(') ',1)[1].split()
        return {'starttime':fields[19],'exe':str((folder/'exe').resolve(strict=True)),
                'name':(folder/'comm').read_text().strip(),'ppid':int(fields[1]),'state':fields[0]}
    except (OSError,IndexError,ValueError):return None
def matches(row):
    current=identity(row['pid'])
    return current and current['state']!='Z' and current['starttime']==row['starttime'] and \
        current['exe']==expected_exe and current['name']=='all_reduce_test' and current['ppid']==961675
out={'term':[],'kill':[],'skipped':[],'remaining':[]}
selected=[]
for row in expected:
    if matches(row):selected.append(row)
    else:out['skipped'].append(row['pid'])
for row in selected:
    try:os.kill(row['pid'],signal.SIGTERM);out['term'].append(row['pid'])
    except ProcessLookupError:pass
deadline=time.monotonic()+10
while time.monotonic()<deadline and any(matches(row) for row in selected):time.sleep(.25)
for row in selected:
    if matches(row):
        try:os.kill(row['pid'],signal.SIGKILL);out['kill'].append(row['pid'])
        except ProcessLookupError:pass
deadline=time.monotonic()+3
while time.monotonic()<deadline and any(matches(row) for row in selected):time.sleep(.25)
out['remaining']=[row['pid'] for row in selected if matches(row)]
print(json.dumps(out,separators=(',',':')))
raise SystemExit(1 if out['remaining'] else 0)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.188' and args['authorize_cleanup'] is True and args['trial']=='trial2'
    receipt=Path('server188-cleanup-clock-trial2.green.json')
    assert not receipt.exists(),'cleanup already attempted; inspect saved receipt instead of replay'
    receipt.write_text(json.dumps(dict(phase='cleanup',processes=args['processes'])),encoding='utf-8')
    folder=Path(__file__).resolve().parent
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    cleaned=remote(args['host'],['python3','-I','-',json.dumps({'processes':args['processes']})],CLEANUP.encode(),timeout=50)
    Path('server188-cleanup-clock-trial2.green.log').write_bytes(cleaned.stdout+cleaned.stderr)
    assert cleaned.returncode==0,'cleanup failed; saved state retained'
    state=dict(phase='check-idle',cleanup=json.loads(cleaned.stdout))
    receipt.write_text(json.dumps(state),encoding='utf-8')
    inventory=dict(version=1,defaults=dict(user='root',devices=list(range(16)),probe_timeout_seconds=35),
                   environments=[dict(name='server188',host='90.90.93.188')])
    env=Path('server188-cleanup-clock-env.json');env.write_text(json.dumps(inventory),encoding='utf-8')
    checked=subprocess.run([sys.executable,str(folder/'npu_status_check.py'),str(env),'--wait-timeout','120','--interval','5'],
                           capture_output=True,timeout=150)
    Path('server188-cleanup-clock-idle.green.log').write_bytes(checked.stdout+checked.stderr)
    npu=json.loads(checked.stdout);state['npu_summary']=npu.get('summary');state['npu_idle']=npu.get('safe_to_use')
    state['phase']='run' if checked.returncode==0 and npu.get('safe_to_use') else 'blocked'
    receipt.write_text(json.dumps(state),encoding='utf-8')
    print(json.dumps(state,separators=(',',':')))
    assert state['phase']=='run','NPU remains occupied or unknown; new trial not launched'
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    test={key:args[key] for key in ('host','revision','trial','directory')}
    invoke(folder/'operator_full_clock188.py',test,'server188-clock-trial2-authorized.args.json')


if __name__=='__main__':
    main()
