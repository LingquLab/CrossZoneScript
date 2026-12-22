import contextlib
import datetime
import json
import pathlib
import shlex
import subprocess

import peer_one_remaining
from peer_one_run import STAGE

REVISION = 'f37e41f4eff5984b8aab32751eafc53eecaac759'
REMOTE = r'''
import hashlib,json,os,pathlib,subprocess,sys,time
from peer_one_run import ensure_idle
root=pathlib.Path(__file__).resolve().parent
revision='f37e41f4eff5984b8aab32751eafc53eecaac759'
assert json.loads((root/'deployment.json').read_text())['revision']==revision
artifacts=json.loads((root/'build-artifacts.json').read_text())
for name,digest in artifacts.items():
 assert hashlib.sha256((root/'build'/name).read_bytes()).hexdigest()==digest
matrix=root/'one-jetty-matrix'
values=[json.loads(p.read_text()) for p in matrix.glob('*/*/*/result.json')]
assert all(v['revision']==revision and v['payload_verified'] and v['worker_exit_checked'] for v in values)
print(json.dumps({'artifact_hashes_verified':artifacts,'passed_count':len(values),'completed':[{'path':v['path'],'tokens':v['tokens_per_peer'],'group':v['tokens_per_wqe']} for v in values]}),flush=True)
current=matrix/'current-attempt.json'
if current.is_file():
 attempt=pathlib.Path(json.loads(current.read_text())['attempt'])
 receipt=json.loads((attempt/'receipt.json').read_text())
 print(json.dumps({'last_receipt':receipt}),flush=True)
active=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid(): continue
 try:
  exe=os.readlink(proc/'exe')
  args=proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))
  own_worker=exe.startswith(str(root/'build')+'/')
  own_controller=len(args)>1 and args[1] in [str(root/'peer_one_run.py'),str(root/'launch_grouped_case.py')]
  if own_worker or own_controller: active.append({'pid':int(proc.name),'exe':exe})
 except (FileNotFoundError,ProcessLookupError,PermissionError): pass
print(json.dumps({'remaining_task_processes':active}),flush=True)
assert not active,'Prior test processes are still active; do not replay'
keys={(v['path'],v['tokens_per_wqe'],v['tokens_per_peer']) for v in values}
selected=next((path for path in ['within_4p','same_zone_across_4p'] if any((path,g,t) not in keys for g in [8,16] for t in [8,16,32])),None)
if selected is None:
 print(json.dumps({'all_cases_already_passed':True}),flush=True)
 raise SystemExit(0)
devices=[0,1,2,3] if selected=='within_4p' else [0,4,8,12]
ensure_idle(devices)
e=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert e.returncode==0
env=dict(v.split('=',1) for v in e.stdout.decode().split(chr(0)) if '=' in v)
env.update(ASCEND_GLOBAL_LOG_LEVEL='3',ASCEND_SLOG_PRINT_TO_STDOUT='1')
probe="""
import ctypes,json,sys
acl=ctypes.CDLL('libascendcl.so')
acl.aclInit.argtypes=[ctypes.c_char_p]
acl.aclrtSetDevice.argtypes=[ctypes.c_int]
acl.aclrtResetDevice.argtypes=[ctypes.c_int]
acl.aclGetRecentErrMsg.restype=ctypes.c_char_p
init=acl.aclInit(None)
set_device=acl.aclrtSetDevice(0) if init==0 else None
recent=acl.aclGetRecentErrMsg()
reset=acl.aclrtResetDevice(0) if set_device==0 else None
finalize=acl.aclFinalize() if init==0 else None
print(json.dumps({'acl_probe':True,'device':0,'init':init,'set_device':set_device,'reset_own_context':reset,'finalize':finalize,'recent_error':recent.decode(errors='replace')[:500] if recent else ''}),flush=True)
sys.exit(0 if (init,set_device,reset,finalize)==(0,0,0,0) else 1)
"""
evidence=root/'runtime-evidence'; evidence.mkdir(exist_ok=True)
log=evidence/('device0-readiness-'+time.strftime('%Y%m%dT%H%M%S')+'.log')
p=subprocess.run([sys.executable,'-c',probe],env=env,capture_output=True,text=True,timeout=195)
log.write_text(p.stdout+p.stderr)
records=[]
for line in p.stdout.splitlines():
 try: value=json.loads(line)
 except ValueError: continue
 if value.get('acl_probe'): records.append(value)
print(json.dumps({'device0_probe_exit':p.returncode,'probe':records,'saved_log':str(log)}),flush=True)
if p.returncode: raise SystemExit(p.returncode)
assert len(records)==1 and records[0]['set_device']==0
'''


def ssh(remote, command, timeout=60):
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                             '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=6',
                             'root@90.90.93.79', command], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        print(result.stdout[-8000:], end='')
        raise RuntimeError(result.stderr[-2000:] or 'Remote readiness failed; inspect saved stdout')
    return result.stdout


def main():
    state = json.loads((STAGE/'peer-one-deploy-state.json').read_text())
    assert state['revision'] == REVISION
    remote = state['remote']
    source = STAGE/'peer_one_recovery_check.py'
    source.write_text(REMOTE, encoding='utf-8')
    uploaded = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', str(source),
                               'root@90.90.93.79:'+remote+'/'], capture_output=True, text=True, timeout=30)
    assert uploaded.returncode == 0, uploaded.stderr[-1000:]
    print(ssh(remote, 'python3 -u '+shlex.quote(remote+'/peer_one_recovery_check.py'), timeout=245), end='')
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    log = STAGE/('peer-one-recovery-run-'+stamp+'.log')
    with log.open('w', encoding='utf-8') as stream, contextlib.redirect_stdout(stream):
        peer_one_remaining.main()
    query = ("import pathlib,json; root=pathlib.Path("+repr(remote+'/one-jetty-matrix')+"); "
             "values=[json.loads(p.read_text()) for p in root.glob('*/*/*/result.json')]; "
             "assert len(values)==12; "
             "assert {(v['path'],v['tokens_per_wqe'],v['tokens_per_peer']) for v in values}=={(p,g,t) for p in ['within_4p','same_zone_across_4p'] for g in [8,16] for t in [8,16,32]}; "
             "assert all(v['revision']=='"+REVISION+"' and v['payload_verified'] and v['worker_exit_checked'] and v['jettys_created_per_rank']==3 and v['forwarders_per_rank']==3 for v in values); "
             "fields=['path','tokens_per_peer','tokens_per_wqe','system_send_GBps','system_duration_us','wqes_per_rank','wqe_token_histogram_per_rank','payload_verified','worker_exit_checked','jettys_created_per_rank','forwarders_per_rank']; "
             "print(json.dumps({'all_12_cases_passed':True,'revision':'"+REVISION+"','matrix':str(root),'cases':[{k:v[k] for k in fields} for v in values]}))")
    output = ssh(remote, 'python3 -c '+shlex.quote(query), timeout=30)
    assert len(output.encode()) < 16000
    print(output, end='')


if __name__ == '__main__':
    main()
