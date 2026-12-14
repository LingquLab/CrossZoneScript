"""Verify/deploy without NPU use, then run one CPU-prestarted m128 comparison case."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import build

WORK = Path('D:/7_server_check/crose-zone/podc-m128-prestart-948612e9')

INSTALL = r'''import base64,hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);files=FILES_VALUE
def install():
 root.mkdir(parents=True,exist_ok=True)
 for name,item in files.items():
  data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256']
  p=root/name
  if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
install()
container_source=CONTAINER_VALUE
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=container_source,capture_output=True,text=True,timeout=20)
assert p.returncode==0,'Container script deployment failed: '+p.stderr[-600:]
p=subprocess.run(['docker','exec','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'verify_server.py')],capture_output=True,text=True,timeout=115)
assert p.returncode==0,'Offline source/cache verification failed: '+p.stderr[-1000:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
print(json.dumps(dict(pass_=True,npu_initialized=False,branches=result['branches'])))
'''


def source():
    files = {name: dict(data=base64.b64encode(code.encode()).decode(), sha256=hashlib.sha256(code.encode()).hexdigest())
             for name, code in build.files().items()}
    container = '''import base64,hashlib,pathlib
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];p=root/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
'''.replace('ROOT_VALUE', repr(build.ROOT)).replace('FILES_VALUE', repr(files))
    install = INSTALL.replace('ROOT_VALUE', repr(build.ROOT)).replace('FILES_VALUE', repr(files)).replace('CONTAINER_VALUE', repr(container))
    clean_old = '''import json,pathlib
root=pathlib.Path(OLD_VALUE);active=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdecimal():continue
 try:
  argv=(path/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in argv for name in ['worker.py','lease.py','launch.py']):active.append(int(path.name))
 except OSError:pass
assert not active,'Old m128 workers still active'
print('{}')
'''.replace('OLD_VALUE', repr(build.OLD_ROOT))
    return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import fcntl,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);old=pathlib.Path(OLD_VALUE)
with open('/tmp/podc-m128-prestart-preparation-948612e9.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 assert not (root/'prestart-once-receipt.json').exists(),'Prestart attempt already accepted; inspect saved state'
 previous=json.loads((old/'environment-smoke-state.json').read_text())
 assert previous['run_id']==PREVIOUS_VALUE and previous['stage']=='environment_case_failed_or_incomplete'
 assert len(previous['cleanup'])==8 and all(not row['active_task_processes'] for row in previous['cleanup'])
 state=dict(stage='offline_preparation',pass_=False,commit=COMMIT_VALUE,world=64,npu_initialized=False,nodes=[])
 root.mkdir(parents=True,exist_ok=True)
 def ssh(host,source,timeout):
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=source,capture_output=True,text=True,timeout=timeout)
  assert p.returncode==0,p.stderr[-1200:]
  return json.loads(p.stdout)
 def one(host):
  ssh(host,CLEAN_VALUE,25)
  result=ssh(host,INSTALL_VALUE,165)
  return dict(host=host,**result)
 try:
  with ThreadPoolExecutor(max_workers=8) as pool:state['nodes']=list(pool.map(one,['7.248.102.'+str(i) for i in range(57,65)]))
  assert len(state['nodes'])==8 and all(row['pass_'] for row in state['nodes'])
  state.update(stage='offline_ready',pass_=True)
 except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1600:])
 state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
 (root/'offline-state.json').write_text(json.dumps(state,indent=2))
 if not state['pass_']:print(json.dumps(state));raise SystemExit(1)
 files=FILES_VALUE
 import base64,hashlib
 for name,item in files.items():
  data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];(root/name).write_bytes(data)
 p=subprocess.run(['python3','-B',str(root/'run_server.py')],capture_output=True,text=True,timeout=2920)
 assert p.stdout.strip(),'Prestart controller ended without summary; inspect saved state: '+p.stderr[-1200:]
 result=json.loads(p.stdout);print(json.dumps(result))
'''.replace('ROOT_VALUE', repr(build.ROOT)).replace('OLD_VALUE', repr(build.OLD_ROOT)).replace('PREVIOUS_VALUE', repr(build.PREVIOUS_RUN)).replace('COMMIT_VALUE', repr(build.COMMIT)).replace('CLEAN_VALUE', repr(clean_old)).replace('INSTALL_VALUE', repr(install)).replace('FILES_VALUE', repr(files))


def main():
    ssh = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    result = subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'), '-T',
        '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
        '-p', '8120', 'root@7.221.134.132', 'python3 -B -'], input=source(),
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3220)
    if result.returncode:
        raise RuntimeError('Prestart execution failed; inspect saved state before replay: ' + result.stderr[-1400:])
    state = json.loads(result.stdout)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / 'prestart-state.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
    payload = json.dumps(state)
    assert len(payload.encode()) < 60000
    print(payload)
    return 0 if state.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
