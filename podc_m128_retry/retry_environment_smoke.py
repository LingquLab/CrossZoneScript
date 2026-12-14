"""One explicitly authorized fresh attempt after the recorded terminal smoke run."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import prepare
from environment_smoke import remote_source

PREVIOUS_RUN = '20261214T042720Z-m128-bs256-environment-smoke'
ATTEMPT = 'm128-bs256-explicit-retry-20261214-1'

VERIFY = r'''import json,subprocess
p=subprocess.run(['docker','exec','deepep_test','bash','-c',
 '. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B ROOT_VALUE/verify_server.py'],
 capture_output=True,text=True,timeout=115)
assert p.returncode==0,'Offline artifact verification failed: '+p.stderr[-1000:]
result=json.loads(p.stdout);assert result['pass_'] and not result['npu_initialized']
print(json.dumps(result))
'''


def command_source():
    source = remote_source()
    verify = VERIFY.replace('ROOT_VALUE', prepare.ROOT)
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import fcntl,hashlib,json,subprocess,sys
root=Path(ROOT_VALUE);sys.path.insert(0,str(root))
import controller
with open('/tmp/podc-m128-explicit-retry-948612e9.lock','a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 ready=json.loads((root/'offline-state.json').read_text())
 assert ready['pass_'] and ready['commit']=='409f609c672d16b368ea97001daa91b7e8c94012' and ready['world']==64
 previous=(root/'environment-smoke-state.json').read_bytes();state=json.loads(previous)
 assert state['run_id']==PREVIOUS_VALUE and state['stage']=='environment_case_failed_or_incomplete' and not state['pass_'],'Previous attempt changed; inspect saved state before starting'
 cleanup=state['cleanup']
 assert len(cleanup)==8 and {r['host'] for r in cleanup}==set(controller.HOSTS) and all(not r['active_task_processes'] for r in cleanup),'Previous cleanup unconfirmed'
 saved=root/(PREVIOUS_VALUE+'-state.json')
 assert json.loads(saved.read_bytes())==state,'Previous immutable run state differs'
 marker=root/(ATTEMPT_VALUE+'-receipt.json')
 assert not marker.exists(),'This authorization was already used; inspect saved state'
 def verify(host):
  result=controller.ssh(host,VERIFY_VALUE,140)
  assert result['pass_'] and not result['npu_initialized']
  return dict(host=host,pass_=True)
 with ThreadPoolExecutor(max_workers=8) as pool:verified=list(pool.map(verify,controller.HOSTS))
 source=SOURCE_VALUE;assert hashlib.sha256(source.encode()).hexdigest()==DIGEST_VALUE
 receipt=dict(stage='launch_requested',previous_run=PREVIOUS_VALUE,previous_state_sha256=hashlib.sha256(previous).hexdigest(),offline_verified=verified,observed_at_utc=datetime.now(timezone.utc).isoformat())
 with marker.open('x') as handle:json.dump(receipt,handle,indent=2)
 path=root/(ATTEMPT_VALUE+'.py');path.write_text(source)
 p=subprocess.run(['python3','-B',str(path)],capture_output=True,text=True,timeout=2700)
 assert p.stdout.strip(),'No smoke summary; inspect saved state: '+p.stderr[-1000:]
 result=json.loads(p.stdout);receipt.update(stage='controller_returned',run_id=result.get('run_id'),pass_=result.get('pass_',False));marker.write_text(json.dumps(receipt,indent=2))
 print(json.dumps(result))
'''.replace('ROOT_VALUE', repr(prepare.ROOT)).replace('PREVIOUS_VALUE', repr(PREVIOUS_RUN)).replace('ATTEMPT_VALUE', repr(ATTEMPT)).replace('VERIFY_VALUE', repr(verify)).replace('SOURCE_VALUE', repr(source)).replace('DIGEST_VALUE', repr(hashlib.sha256(source.encode()).hexdigest()))


def main():
    candidate = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    process = subprocess.run([
        str(candidate) if candidate.is_file() else shutil.which('ssh'), '-T',
        '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
        '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
    ], input=command_source(), capture_output=True, text=True, encoding='utf-8',
        errors='replace', timeout=2910)
    if process.returncode:
        raise RuntimeError('m128 retry transport failed; inspect state before replay: ' + process.stderr[-1000:])
    result = json.loads(process.stdout)
    prepare.WORK.mkdir(parents=True, exist_ok=True)
    (prepare.WORK / (ATTEMPT + '-state.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if result.get('pass_') else 1


if __name__ == '__main__':
    raise SystemExit(main())
