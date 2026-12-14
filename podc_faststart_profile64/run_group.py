"""Verify runtime files before CPU prestart, then execute one prepared BS group."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import config
import runtime_bundle

WORK = Path('D:/7_server_check/crose-zone/podc-faststart-a627e73-profile64-948612e9')


def source(bs):
    assert bs in (256, 512, 1024)
    files = {name: dict(data=base64.b64encode(code.encode()).decode(), sha256=hashlib.sha256(code.encode()).hexdigest())
             for name, code in runtime_bundle.files().items()}
    write = '''import base64,hashlib,pathlib
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];p=root/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
'''.replace('ROOT_VALUE', repr(runtime_bundle.RUNTIME)).replace('FILES_VALUE', repr(files))
    install = write + '''import json,subprocess
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=WRITE_VALUE,capture_output=True,text=True,timeout=25)
assert p.returncode==0,'Runtime container deployment failed: '+p.stderr[-700:]
p=subprocess.run(['docker','exec','deepep_test','bash','-c','. CANN_VALUE/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'verify_server.py')],capture_output=True,text=True,timeout=150)
assert p.returncode==0,'Runtime cache verification failed: '+p.stderr[-1000:]
result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
print(json.dumps(dict(pass_=True,npu_initialized=False)))
'''.replace('CANN_VALUE', config.CANN).replace('WRITE_VALUE', repr(write))
    return '''from concurrent.futures import ThreadPoolExecutor
import base64,fcntl,hashlib,json,pathlib,subprocess
assets=pathlib.Path(ASSETS_VALUE);root=pathlib.Path(ROOT_VALUE)
with open('/tmp/podc-faststart-profile64-948612e9-entry.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 ready=json.loads((assets/'offline-state.json').read_text())
 assert ready['pass_'] and ready['commits']==COMMITS_VALUE,'Offline preparation not complete'
 prior=assets/'benchmark-state.json'
 if prior.is_file():
  state=json.loads(prior.read_text());assert state['stage'] in ['ready','group_complete','benchmark_complete'],'Inspect previous active/failed group before any retry'
 def one(host):
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=INSTALL_VALUE,capture_output=True,text=True,timeout=190)
  assert p.returncode==0,host+': '+p.stderr[-1000:]
  result=json.loads(p.stdout);assert result['pass_'] and result['npu_initialized'] is False
  return dict(host=host,**result)
 with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
 root.mkdir(parents=True,exist_ok=True)
 (assets/'runtime-preparation-state.json').write_text(json.dumps(dict(pass_=True,nodes=nodes,npu_initialized=False),indent=2))
 for name,item in FILES_VALUE.items():
  data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];p=root/name
  if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:p.write_bytes(data)
 p=subprocess.run(['python3','-B',str(root/'run_server.py'),BS_VALUE],capture_output=True,text=True,timeout=4700)
 assert p.stdout.strip(),'No group summary; inspect saved state: '+p.stderr[-1400:]
 print(json.dumps(json.loads(p.stdout)))
'''.replace('ASSETS_VALUE', repr(config.ROOT)).replace('ROOT_VALUE', repr(runtime_bundle.RUNTIME)).replace('COMMITS_VALUE', repr(config.COMMITS)).replace('HOSTS_VALUE', repr(config.HOSTS)).replace('BS_VALUE', repr(str(bs))).replace('INSTALL_VALUE', repr(install)).replace('FILES_VALUE', repr(files))


def main(bs):
    ssh = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    p = subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'), '-T', '-o', 'BatchMode=yes',
        '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=15',
        '-o', 'ServerAliveCountMax=3', '-p', '8120', 'root@7.221.134.132', 'python3 -B -'],
        input=source(bs), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=4950)
    if p.returncode:
        raise RuntimeError('Group command failed; inspect state before replay: ' + p.stderr[-1400:])
    result = json.loads(p.stdout)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK/f'bs{bs}-group-state.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    payload=json.dumps(result);assert len(payload.encode())<60000
    print(payload)
    return 0 if result.get('pass_') else 1
